import { Redirect } from "expo-router";

import { store } from "@/db/client";
import { isOnboarded } from "@/features/onboarding-logic";

/** First launch (or an unfinished setup) goes to onboarding; otherwise straight home. */
export default function Index() {
  return <Redirect href={isOnboarded(store) ? "/home" : "/onboarding"} />;
}
