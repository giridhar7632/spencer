import { useMigrations } from "drizzle-orm/expo-sqlite/migrator";
import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect } from "react";
import { AppState, StyleSheet, View } from "react-native";
import { KeyboardProvider } from "react-native-keyboard-controller";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { db, store } from "@/db/client";
import { localDate } from "@/domain/dates";
import { startReminders, useNotificationTaps } from "@/features/notifications";
import { materialize } from "@/features/recurring";
import migrations from "@/db/migrations/migrations";
import { startSync } from "@/sync/runtime";
import { DialogHost, ToastHost, Txt } from "@/ui/components";
import { space, useTheme } from "@/ui/theme";

/** Migrates the local database before any screen reads it. */
export default function RootLayout() {
  const { colors, dark } = useTheme();
  const { success, error } = useMigrations(db, migrations);
  useNotificationTaps(success);
  // Sync starts only once the tables exist; it is a no-op until the user signs in.
  useEffect(() => {
    if (!success) return;
    // Regular payments due while the app was closed are added before anything is shown or synced.
    materialize(store, localDate());
    startSync();
    startReminders();
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") materialize(store, localDate()); // a new day may have started
    });
    return () => sub.remove();
  }, [success]);
  return (
    <SafeAreaProvider>
      <KeyboardProvider>
      <StatusBar style={dark ? "light" : "dark"} />
      {error ? (
        <View style={[styles.center, { backgroundColor: colors.background }]}>
          <Txt variant="heading" accessibilityRole="header">
            Spencer could not open its data
          </Txt>
          <Txt muted>{error.message}</Txt>
        </View>
      ) : success ? (
        <>
          <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colors.background } }}>
            <Stack.Screen name="add" options={{ presentation: "modal" }} />
            <Stack.Screen name="entry" options={{ presentation: "modal" }} />
            <Stack.Screen name="recurring" options={{ presentation: "modal" }} />
            <Stack.Screen name="voice" options={{ presentation: "modal" }} />
          </Stack>
          <ToastHost />
          <DialogHost />
        </>
      ) : (
        <View style={[styles.center, { backgroundColor: colors.background }]} />
      )}
      </KeyboardProvider>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, justifyContent: "center", padding: space.xl, gap: space.sm },
});
