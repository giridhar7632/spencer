import { router } from "expo-router";

import { store } from "@/db/client";
import { askAfterOnboarding } from "@/features/notifications";
import { OnboardingFlow } from "@/features/onboarding";

export default function OnboardingScreen() {
  const done = () => {
    router.replace("/home");
    void askAfterOnboarding(); // the OS prompt for the monthly summary (asked once)
  };
  return <OnboardingFlow store={store} onDone={done} />;
}
