/**
 * spencer://auth/callback: where Supabase sends the browser back after Google sign-in. The
 * browser flow usually picks the redirect up itself; this route covers Android delivering it as
 * a deep link (or the app having been closed meanwhile). It finishes the sign-in, links this
 * phone's data to the account, and returns to Settings.
 */
import { router, useLocalSearchParams } from "expo-router";
import { useEffect } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";
import { bindAccount } from "@/sync/runtime";
import { completeSignIn } from "@/sync/session";
import { useTheme } from "@/ui/theme";

export default function AuthCallback() {
  const { colors } = useTheme();
  const params = useLocalSearchParams();
  useEffect(() => {
    void (async () => {
      if (!(await completeSignIn(params))) await bindAccount();
      if (router.canGoBack()) router.back();
      else router.replace("/account");
    })();
    // Runs once for the redirect that opened this screen.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <View style={[styles.center, { backgroundColor: colors.background }]}>
      <ActivityIndicator color={colors.primary} accessibilityLabel="Signing in" />
    </View>
  );
}

const styles = StyleSheet.create({ center: { flex: 1, alignItems: "center", justifyContent: "center" } });
