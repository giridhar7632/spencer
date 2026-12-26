import { router } from "expo-router";

import { store } from "@/db/client";
import { OnboardingFlow } from "@/features/onboarding";

export default function OnboardingScreen() {
  return <OnboardingFlow store={store} onDone={() => router.replace("/home")} />;
}
