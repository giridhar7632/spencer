-- Direct Supabase mode (EXPO_PUBLIC_BACKEND=supabase): the phone calls these functions through
-- Supabase's API (POST /rest/v1/rpc/<name>) with the signed-in user's token. The tables stay in
-- the `app` schema, which Supabase does not expose, so these functions are the only way in.
--
-- Each function is SECURITY DEFINER: it runs as the owner of the tables, finds the caller with
-- auth.uid(), and touches only that user's rows. They speak the same JSON as the Python
-- server's /sync endpoints, so the phone's sync engine works unchanged with either backend:
-- per-operation results, replayed op ids answer "duplicate", stale versions are settled by
-- last-writer-wins on the client time capped at now + 2 minutes (ties on op id, losers logged in
-- sync_conflicts), a name clash answers DUPLICATE_NAME with the existing id, and a missing
-- parent record is a retryable SYNC_DEPENDENCY_MISSING that is not remembered.
--
-- Difference from the Python server: business rules beyond the table constraints (refund caps,
-- which account types a payment method may use, archived accounts) are checked by the phone
-- only. Every CHECK, foreign key and unique index still applies.

BEGIN;

-- ---- helpers (in app, so the API can't call them) --------------------------------------

-- The caller's app.users id. Creates the user on first call, like the server's sign-in.
CREATE OR REPLACE FUNCTION app.sb_user_id() RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_sub text := auth.uid()::text;
  v_email text := auth.jwt() ->> 'email';
  v_id uuid;
  v_deleted timestamptz;
BEGIN
  IF v_sub IS NULL THEN
    RAISE EXCEPTION 'not signed in' USING ERRCODE = '42501';
  END IF;
  SELECT id, deleted_at INTO v_id, v_deleted FROM app.users WHERE auth_subject = v_sub;
  IF v_id IS NULL THEN
    INSERT INTO app.users (auth_subject, email) VALUES (v_sub, v_email)
      ON CONFLICT (auth_subject) DO NOTHING RETURNING id INTO v_id;
    IF v_id IS NULL THEN
      SELECT id INTO v_id FROM app.users WHERE auth_subject = v_sub;
    END IF;
    INSERT INTO app.user_sync_state (user_id) VALUES (v_id) ON CONFLICT DO NOTHING;
  ELSIF v_deleted IS NOT NULL THEN
    RAISE EXCEPTION 'USER_DELETED' USING ERRCODE = '42501';
  ELSIF v_email IS NOT NULL THEN
    UPDATE app.users SET email = v_email, updated_at = now()
     WHERE id = v_id AND email IS DISTINCT FROM v_email;
  END IF;
  RETURN v_id;
END $$;

CREATE OR REPLACE FUNCTION app.sb_table(p_entity text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
  SELECT CASE p_entity
    WHEN 'account' THEN 'accounts'
    WHEN 'payment_method_default' THEN 'payment_method_defaults'
    WHEN 'category' THEN 'categories'
    WHEN 'trip' THEN 'trips'
    WHEN 'income_source' THEN 'income_sources'
    WHEN 'recurring_transaction' THEN 'recurring_transactions'
    WHEN 'transaction' THEN 'transactions'
  END
$$;

-- Columns a client may set: everything except the sync columns the server owns and the
-- importer's private bookkeeping.
CREATE OR REPLACE FUNCTION app.sb_writable(p_table text) RETURNS text[]
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
  SELECT coalesce(array_agg(attname::text ORDER BY attnum), '{}')
    FROM pg_attribute
   WHERE attrelid = format('app.%I', p_table)::regclass
     AND attnum > 0 AND NOT attisdropped
     AND attname NOT IN ('id', 'user_id', 'version', 'server_seq', 'client_updated_at',
                         'created_at', 'updated_at', 'deleted_at',
                         'import_batch_id', 'import_row_number', 'notion_page_id')
$$;

-- A row as the sync API sends it: every column except user_id and private bookkeeping.
CREATE OR REPLACE FUNCTION app.sb_public(p_row jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
  SELECT p_row - 'user_id' - 'import_batch_id' - 'import_row_number' - 'notion_page_id'
$$;

CREATE OR REPLACE FUNCTION app.sb_record(p_table text, p_user uuid, p_id uuid, p_lock boolean DEFAULT false)
RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_row jsonb;
BEGIN
  EXECUTE format('SELECT to_jsonb(t) FROM app.%I t WHERE t.user_id = $1 AND t.id = $2 %s',
                 p_table, CASE WHEN p_lock THEN 'FOR UPDATE' ELSE '' END)
     INTO v_row USING p_user, p_id;
  RETURN v_row;
END $$;

-- The next per-user sequence number. The row lock is held until the call ends, so one user's
-- writes are serialised and sequence order is commit order (same as the server).
CREATE OR REPLACE FUNCTION app.sb_next_seq(p_user uuid) RETURNS bigint
LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $$
  UPDATE app.user_sync_state SET last_seq = last_seq + 1 WHERE user_id = p_user RETURNING last_seq
$$;

CREATE OR REPLACE FUNCTION app.sb_rejected(p_op_id text, p_code text, p_retryable boolean,
                                           p_detail text, p_existing uuid DEFAULT NULL)
RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
  SELECT jsonb_build_object(
    'op_id', p_op_id,
    'status', 'rejected',
    'error', jsonb_strip_nulls(jsonb_build_object(
      'code', p_code, 'retryable', p_retryable, 'detail', p_detail, 'existing_id', p_existing::text
    ))
  )
$$;

-- Write one upsert or delete. Returns the stored record, or NULL for deleting a record the
-- server never had (created and deleted offline). Raises on constraint violations.
CREATE OR REPLACE FUNCTION app.sb_write(p_table text, p_user uuid, p_id uuid, p_kind text,
                                        p_data jsonb, p_current jsonb, p_when timestamptz)
RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_cols text[];
  v_list text;
  v_vals text;
  v_old text;
  v_changed boolean;
BEGIN
  IF p_kind = 'delete' THEN
    IF p_current IS NULL THEN
      RETURN NULL;
    END IF;
    IF p_current ->> 'deleted_at' IS NOT NULL THEN
      RETURN p_current;  -- already a tombstone
    END IF;
    EXECUTE format(
      'UPDATE app.%I SET deleted_at = now(), version = version + 1, server_seq = $1,
              client_updated_at = $2, updated_at = now()
        WHERE user_id = $3 AND id = $4', p_table)
      USING app.sb_next_seq(p_user), p_when, p_user, p_id;
    RETURN app.sb_record(p_table, p_user, p_id);
  END IF;

  IF p_table = 'payment_method_defaults' AND p_current IS NOT NULL
     AND p_current ->> 'payment_method' IS DISTINCT FROM p_data ->> 'payment_method' THEN
    RAISE EXCEPTION 'PAYMENT_DEFAULT_METHOD_IMMUTABLE';
  END IF;

  SELECT array_agg(c) INTO v_cols FROM unnest(app.sb_writable(p_table)) AS c WHERE p_data ? c;
  v_cols := coalesce(v_cols, '{}');
  v_list := (SELECT string_agg(format('%I', c), ', ') FROM unnest(v_cols) AS c);
  v_vals := (SELECT string_agg(format('r.%I', c), ', ') FROM unnest(v_cols) AS c);
  v_old := (SELECT string_agg(format('t.%I', c), ', ') FROM unnest(v_cols) AS c);

  IF p_current IS NULL THEN
    EXECUTE format(
      'INSERT INTO app.%1$I (id, user_id, version, server_seq, client_updated_at, created_at, updated_at, deleted_at%2$s)
       SELECT $1, $2, 1, $3, $4, now(), now(), NULL%3$s FROM jsonb_populate_record(NULL::app.%1$I, $5) r',
      p_table,
      CASE WHEN v_list IS NULL THEN '' ELSE ', ' || v_list END,
      CASE WHEN v_vals IS NULL THEN '' ELSE ', ' || v_vals END)
      USING p_id, p_user, app.sb_next_seq(p_user), p_when, p_data;
    RETURN app.sb_record(p_table, p_user, p_id);
  END IF;

  IF v_list IS NULL THEN
    v_changed := p_current ->> 'deleted_at' IS NOT NULL;
  ELSE
    EXECUTE format(
      'SELECT ROW(%2$s) IS DISTINCT FROM ROW(%3$s)
         FROM app.%1$I t, jsonb_populate_record(NULL::app.%1$I, $1) r
        WHERE t.user_id = $2 AND t.id = $3', p_table, v_vals, v_old)
      INTO v_changed USING p_data, p_user, p_id;
    v_changed := v_changed OR p_current ->> 'deleted_at' IS NOT NULL;
  END IF;
  IF NOT v_changed THEN
    RETURN p_current;  -- nothing to store; the version stays
  END IF;

  EXECUTE format(
    'UPDATE app.%1$I t SET %2$s version = t.version + 1, server_seq = $1, client_updated_at = $2,
            updated_at = now(), deleted_at = NULL
       FROM jsonb_populate_record(NULL::app.%1$I, $3) r
      WHERE t.user_id = $4 AND t.id = $5',
    p_table,
    coalesce((SELECT string_agg(format('%1$I = r.%1$I', c), ', ') FROM unnest(v_cols) AS c) || ',', ''))
    USING app.sb_next_seq(p_user), p_when, p_data, p_user, p_id;
  RETURN app.sb_record(p_table, p_user, p_id);
END $$;

-- Apply one operation (no replay or error handling: sb_push_one does that).
CREATE OR REPLACE FUNCTION app.sb_apply(p_user uuid, p_op jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_op_id text := p_op ->> 'op_id';
  v_entity text := p_op ->> 'entity';
  v_id uuid := (p_op ->> 'entity_id')::uuid;
  v_kind text := p_op ->> 'kind';
  v_base int := (p_op ->> 'base_version')::int;
  v_when timestamptz := least((p_op ->> 'client_updated_at')::timestamptz, now() + interval '2 minutes');
  v_data jsonb := p_op -> 'data';
  v_table text := app.sb_table(v_entity);
  v_current jsonb;
  v_row jsonb;
  v_server_op text;
  v_client_wins boolean;
BEGIN
  IF v_table IS NULL OR v_kind IS NULL OR v_kind NOT IN ('upsert', 'delete') OR v_base IS NULL OR v_base < 0 THEN
    RETURN app.sb_rejected(v_op_id, 'VALIDATION_ERROR', false, 'unknown entity, kind or base_version');
  END IF;
  IF v_kind = 'upsert' THEN
    IF v_data IS NULL OR jsonb_typeof(v_data) <> 'object' THEN
      RETURN app.sb_rejected(v_op_id, 'VALIDATION_ERROR', false, 'upsert needs data');
    END IF;
    IF v_data ? 'id' AND v_data ->> 'id' <> v_id::text THEN
      RETURN app.sb_rejected(v_op_id, 'VALIDATION_ERROR', false, 'data.id differs from entity_id');
    END IF;
  END IF;

  v_current := app.sb_record(v_table, p_user, v_id, true);

  IF v_current IS NOT NULL AND v_base < (v_current ->> 'version')::int THEN
    -- Conflict: last writer wins on the capped client time; ties break on op id.
    SELECT p.op_id::text INTO v_server_op
      FROM app.processed_operations p
     WHERE p.user_id = p_user AND p.entity = v_entity AND p.entity_id = v_id
       AND (p.result ->> 'status' = 'applied' OR p.result ->> 'winner' = 'client')
     ORDER BY p.created_at DESC
     LIMIT 1;
    v_client_wins := (v_when, v_op_id) > ((v_current ->> 'client_updated_at')::timestamptz, coalesce(v_server_op, ''));
    IF v_client_wins THEN
      v_row := coalesce(app.sb_write(v_table, p_user, v_id, v_kind, v_data, v_current, v_when), v_current);
      INSERT INTO app.sync_conflicts (user_id, entity, entity_id, op_id, winner, base_version, server_version, losing_payload)
      VALUES (p_user, v_entity, v_id, v_op_id::uuid, 'client', v_base, (v_current ->> 'version')::int, app.sb_public(v_current));
      RETURN jsonb_build_object('op_id', v_op_id, 'status', 'conflict_resolved', 'winner', 'client',
        'version', (v_row ->> 'version')::int, 'server_seq', (v_row ->> 'server_seq')::bigint, 'record', app.sb_public(v_row));
    END IF;
    INSERT INTO app.sync_conflicts (user_id, entity, entity_id, op_id, winner, base_version, server_version, losing_payload)
    VALUES (p_user, v_entity, v_id, v_op_id::uuid, 'server', v_base, (v_current ->> 'version')::int,
            CASE WHEN v_kind = 'upsert' THEN v_data ELSE '{"deleted": true}'::jsonb END);
    RETURN jsonb_build_object('op_id', v_op_id, 'status', 'conflict_resolved', 'winner', 'server',
      'version', (v_current ->> 'version')::int, 'server_seq', (v_current ->> 'server_seq')::bigint,
      'record', app.sb_public(v_current));
  END IF;

  v_row := app.sb_write(v_table, p_user, v_id, v_kind, v_data, v_current, v_when);
  IF v_row IS NULL THEN
    RETURN jsonb_build_object('op_id', v_op_id, 'status', 'applied', 'version', 0);
  END IF;
  RETURN jsonb_build_object('op_id', v_op_id, 'status', 'applied',
    'version', (v_row ->> 'version')::int, 'server_seq', (v_row ->> 'server_seq')::bigint);
END $$;

-- One operation with replay, a savepoint (the inner BEGIN ... EXCEPTION block) and error codes.
CREATE OR REPLACE FUNCTION app.sb_push_one(p_user uuid, p_op jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_op_id text := p_op ->> 'op_id';
  v_table text := app.sb_table(p_op ->> 'entity');
  v_stored jsonb;
  v_result jsonb;
  v_constraint text;
  v_message text;
  v_existing uuid;
BEGIN
  BEGIN
    PERFORM v_op_id::uuid, (p_op ->> 'entity_id')::uuid, (p_op ->> 'client_updated_at')::timestamptz;
  EXCEPTION WHEN OTHERS THEN
    RETURN app.sb_rejected(v_op_id, 'VALIDATION_ERROR', false, 'op_id, entity_id or client_updated_at is invalid');
  END;

  SELECT p.result INTO v_stored FROM app.processed_operations p
   WHERE p.op_id = v_op_id::uuid AND p.user_id = p_user;
  IF v_stored IS NOT NULL THEN
    RETURN v_stored || '{"status": "duplicate"}'::jsonb;
  END IF;

  BEGIN
    v_result := app.sb_apply(p_user, p_op);
  EXCEPTION
    WHEN unique_violation THEN
      GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
      IF v_constraint LIKE 'pk\_%' THEN
        v_result := app.sb_rejected(v_op_id, 'ID_IN_USE', false, 'Id is already used by another record');
      ELSIF v_constraint = 'ux_' || v_table || '_name' THEN
        EXECUTE format('SELECT id FROM app.%I WHERE user_id = $1 AND lower(name) = lower($2)
                          AND deleted_at IS NULL AND id <> $3', v_table)
           INTO v_existing USING p_user, p_op -> 'data' ->> 'name', (p_op ->> 'entity_id')::uuid;
        v_result := app.sb_rejected(v_op_id, 'DUPLICATE_NAME', false, 'Name already in use', v_existing);
      ELSIF v_constraint = 'uq_payment_method_defaults_user_method' THEN
        SELECT id INTO v_existing FROM app.payment_method_defaults
         WHERE user_id = p_user AND payment_method = p_op -> 'data' ->> 'payment_method';
        v_result := app.sb_rejected(v_op_id, 'DUPLICATE_NAME', false, 'Name already in use', v_existing);
      ELSE
        v_result := app.sb_rejected(v_op_id, 'CONFLICT', false, v_constraint);
      END IF;
    WHEN foreign_key_violation THEN
      -- A record this one points at hasn't arrived yet: the phone retries later.
      v_result := app.sb_rejected(v_op_id, 'SYNC_DEPENDENCY_MISSING', true, 'REFERENCE_NOT_FOUND');
    WHEN check_violation THEN
      GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
      v_result := app.sb_rejected(v_op_id, 'CONSTRAINT_VIOLATION', false, v_constraint);
    WHEN raise_exception THEN
      GET STACKED DIAGNOSTICS v_message = MESSAGE_TEXT;
      v_result := app.sb_rejected(v_op_id, v_message, false, NULL);
    WHEN OTHERS THEN
      -- not-null, bad dates, bad numbers... The message names the column, never the value.
      GET STACKED DIAGNOSTICS v_message = MESSAGE_TEXT;
      v_result := app.sb_rejected(v_op_id, 'VALIDATION_ERROR', false, left(v_message, 200));
  END;

  -- A retryable rejection is not final: the same op must be able to apply later.
  IF NOT (v_result ->> 'status' = 'rejected' AND (v_result -> 'error' ->> 'retryable')::boolean) THEN
    INSERT INTO app.processed_operations (op_id, user_id, entity, entity_id, result)
    VALUES (v_op_id::uuid, p_user, p_op ->> 'entity', (p_op ->> 'entity_id')::uuid, jsonb_strip_nulls(v_result))
    ON CONFLICT (op_id) DO NOTHING;
  END IF;
  RETURN v_result;
END $$;

-- ---- the API (public schema, callable by signed-in users only) ---------------------------

-- Same shape as GET /api/v1/me. The first call creates the user.
CREATE OR REPLACE FUNCTION public.sync_me() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_id uuid := app.sb_user_id();
BEGIN
  RETURN (SELECT jsonb_build_object('id', u.id, 'email', u.email, 'display_name', u.display_name,
                                    'timezone', u.timezone, 'base_currency', u.base_currency,
                                    'created_at', u.created_at)
            FROM app.users u WHERE u.id = v_id);
END $$;

-- Same shape as POST /api/v1/sync/push: { "results": [ OpResult, ... ] }.
CREATE OR REPLACE FUNCTION public.sync_push(operations jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_user uuid := app.sb_user_id();
  v_results jsonb := '[]'::jsonb;
  v_op jsonb;
BEGIN
  IF jsonb_typeof(operations) <> 'array' OR jsonb_array_length(operations) > 200 THEN
    RAISE EXCEPTION 'operations must be an array of at most 200' USING ERRCODE = '22023';
  END IF;
  FOR v_op IN SELECT value FROM jsonb_array_elements(operations) LOOP
    v_results := v_results || jsonb_build_array(app.sb_push_one(v_user, v_op));
  END LOOP;
  RETURN jsonb_build_object('results', v_results);
END $$;

-- Same shape as GET /api/v1/sync/pull: changes after the cursor, oldest first.
CREATE OR REPLACE FUNCTION public.sync_pull(p_cursor bigint DEFAULT 0, p_limit integer DEFAULT 200)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_user uuid := app.sb_user_id();
  v_limit int := greatest(1, least(coalesce(p_limit, 200), 500));
  v_cursor bigint := greatest(coalesce(p_cursor, 0), 0);
  v_found jsonb;
  v_count int;
  v_page jsonb;
BEGIN
  WITH changes AS (
    SELECT 'account' AS entity, t.server_seq, to_jsonb(t) AS rec FROM app.accounts t WHERE t.user_id = v_user AND t.server_seq > v_cursor
    UNION ALL SELECT 'payment_method_default', t.server_seq, to_jsonb(t) FROM app.payment_method_defaults t WHERE t.user_id = v_user AND t.server_seq > v_cursor
    UNION ALL SELECT 'category', t.server_seq, to_jsonb(t) FROM app.categories t WHERE t.user_id = v_user AND t.server_seq > v_cursor
    UNION ALL SELECT 'trip', t.server_seq, to_jsonb(t) FROM app.trips t WHERE t.user_id = v_user AND t.server_seq > v_cursor
    UNION ALL SELECT 'income_source', t.server_seq, to_jsonb(t) FROM app.income_sources t WHERE t.user_id = v_user AND t.server_seq > v_cursor
    UNION ALL SELECT 'recurring_transaction', t.server_seq, to_jsonb(t) FROM app.recurring_transactions t WHERE t.user_id = v_user AND t.server_seq > v_cursor
    UNION ALL SELECT 'transaction', t.server_seq, to_jsonb(t) FROM app.transactions t WHERE t.user_id = v_user AND t.server_seq > v_cursor
  ), page AS (
    SELECT * FROM changes ORDER BY server_seq LIMIT v_limit + 1
  )
  SELECT coalesce(jsonb_agg(jsonb_build_object('entity', entity, 'server_seq', server_seq, 'record', app.sb_public(rec))
                            ORDER BY server_seq), '[]'::jsonb), count(*)
    INTO v_found, v_count FROM page;
  v_page := CASE WHEN v_count > v_limit THEN v_found - v_limit ELSE v_found END;
  RETURN jsonb_build_object(
    'changes', v_page,
    'next_cursor', CASE WHEN jsonb_array_length(v_page) = 0 THEN v_cursor
                        ELSE (v_page -> -1 ->> 'server_seq')::bigint END,
    'has_more', v_count > v_limit
  );
END $$;

-- Deletes every row of the caller (all tables cascade from app.users) and their sign-in.
CREATE OR REPLACE FUNCTION public.delete_my_account() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_sub uuid := auth.uid();
BEGIN
  IF v_sub IS NULL THEN
    RAISE EXCEPTION 'not signed in' USING ERRCODE = '42501';
  END IF;
  DELETE FROM app.users WHERE auth_subject = v_sub::text;
  DELETE FROM auth.users WHERE id = v_sub;
END $$;

-- ---- voice quota, called by the LLM function on Vercel with the user's token ------------

-- Reserves one of today's extractions (50 per local day in the user's timezone). Failures from
-- an outage ('unavailable') don't count. Returns {ok, log_id, remaining} or {ok: false, code, ...}.
CREATE OR REPLACE FUNCTION public.voice_begin(p_model text, p_input_chars integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  c_daily_limit constant int := 50;
  v_user uuid := app.sb_user_id();
  v_tz text;
  v_day_start timestamptz;
  v_used int;
  v_id bigint;
BEGIN
  SELECT timezone INTO v_tz FROM app.users WHERE id = v_user;
  v_day_start := date_trunc('day', now() AT TIME ZONE v_tz) AT TIME ZONE v_tz;
  PERFORM pg_advisory_xact_lock(hashtext('voice:' || v_user::text));
  SELECT count(*) INTO v_used FROM app.voice_extraction_logs
   WHERE user_id = v_user AND created_at >= v_day_start AND outcome <> 'unavailable';
  IF v_used >= c_daily_limit THEN
    RETURN jsonb_build_object('ok', false, 'code', 'VOICE_QUOTA_EXCEEDED', 'limit', c_daily_limit,
      'retry_after_seconds', greatest(1, ceil(extract(epoch FROM v_day_start + interval '1 day' - now()))::int));
  END IF;
  INSERT INTO app.voice_extraction_logs (user_id, model, input_chars)
  VALUES (v_user, left(coalesce(p_model, 'unknown'), 100), greatest(coalesce(p_input_chars, 0), 0))
  RETURNING id INTO v_id;
  RETURN jsonb_build_object('ok', true, 'log_id', v_id, 'remaining', c_daily_limit - v_used - 1);
END $$;

-- Records how a reserved extraction went. Metadata only, never the text.
CREATE OR REPLACE FUNCTION public.voice_finish(p_log_id bigint, p_outcome text, p_latency_ms integer,
                                               p_proposals integer, p_input_tokens integer, p_output_tokens integer)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_user uuid := app.sb_user_id();
BEGIN
  UPDATE app.voice_extraction_logs
     SET outcome = p_outcome, latency_ms = p_latency_ms, proposals = p_proposals,
         input_tokens = p_input_tokens, output_tokens = p_output_tokens
   WHERE user_id = v_user AND id = p_log_id AND outcome = 'started';
END $$;

-- ---- permissions --------------------------------------------------------------------------

REVOKE ALL ON FUNCTION app.sb_user_id(), app.sb_table(text), app.sb_writable(text), app.sb_public(jsonb),
  app.sb_record(text, uuid, uuid, boolean), app.sb_next_seq(uuid),
  app.sb_rejected(text, text, boolean, text, uuid),
  app.sb_write(text, uuid, uuid, text, jsonb, jsonb, timestamptz),
  app.sb_apply(uuid, jsonb), app.sb_push_one(uuid, jsonb) FROM PUBLIC;

REVOKE ALL ON FUNCTION public.sync_me(), public.sync_push(jsonb), public.sync_pull(bigint, integer),
  public.delete_my_account(), public.voice_begin(text, integer),
  public.voice_finish(bigint, text, integer, integer, integer, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.sync_me(), public.sync_push(jsonb), public.sync_pull(bigint, integer),
  public.delete_my_account(), public.voice_begin(text, integer),
  public.voice_finish(bigint, text, integer, integer, integer, integer) TO authenticated;

COMMIT;
