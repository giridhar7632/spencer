import type { ExpoConfig } from "expo/config";

const config: ExpoConfig = {
  name: "Spencer",
  slug: "spencer",
  scheme: "spencer",
  version: "0.1.0",
  orientation: "portrait",
  icon: "./assets/icon.png",
  userInterfaceStyle: "automatic",
  ios: { supportsTablet: true, bundleIdentifier: "app.spencer.mobile" },
  android: {
    package: "app.spencer.mobile",
    adaptiveIcon: {
      backgroundColor: "#CAF0F8",
      foregroundImage: "./assets/android-icon-foreground.png",
      monochromeImage: "./assets/android-icon-monochrome.png",
    },
    predictiveBackGestureEnabled: false,
  },
  plugins: [
    "expo-router",
    "expo-sqlite",
    "expo-secure-store",
    "expo-sharing",
    "expo-web-browser",
    [
      "expo-notifications",
      {
        // Local notifications only (no push), so no APNs entitlement or Firebase file is needed.
        icon: "./assets/notification-icon.png",
        color: "#023E8A",
        enableRemoteNotifications: false,
      },
    ],
    [
      "expo-speech-recognition",
      {
        microphonePermission: "Spencer listens while you hold the Add button, to note expenses by voice.",
        speechRecognitionPermission: "Spencer turns what you say into text on your phone, to note expenses by voice.",
      },
    ],
    [
      "expo-splash-screen",
      {
        // The logo (light-cyan squircle, French-blue sprout) on the app's own background.
        image: "./assets/splash-icon.png",
        imageWidth: 160,
        backgroundColor: "#FFFFFF",
        dark: { image: "./assets/splash-icon.png", backgroundColor: "#0F0F10" },
      },
    ],
    [
      "expo-font",
      {
        // Embedded at build time (no runtime loading). Names are the fonts' PostScript names.
        fonts: [
          "./assets/fonts/Montserrat-SemiBold.ttf",
          "./assets/fonts/Montserrat-Bold.ttf",
          "./assets/fonts/Montserrat-ExtraBold.ttf",
          "./assets/fonts/SourceSans3-Regular.ttf",
          "./assets/fonts/SourceSans3-Medium.ttf",
          "./assets/fonts/SourceSans3-SemiBold.ttf",
          "./assets/fonts/SourceSans3-Bold.ttf",
        ],
      },
    ],
  ],
  experiments: { typedRoutes: true },
};

export default config;
