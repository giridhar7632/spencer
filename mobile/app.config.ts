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
