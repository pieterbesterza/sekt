import type { CapacitorConfig } from "@capacitor/cli";

// The Android app: dist-android/ (built by `npm run build:android`) runs in a WebView served from https://app.sektvideo.com
// (a name the WebView answers itself, never fetched from the internet). That origin is allowed by the API's CORS
// and the bucket's CORS (deploy/bucket-cors.json). The appId (Google Play's package name, set in Play Console) is permanent.
const config: CapacitorConfig = {
  appId: "sekt.ai",
  appName: "SEKT",
  webDir: "dist-android",
  server: { androidScheme: "https", hostname: "app.sektvideo.com" },
  android: { backgroundColor: "#0b0b0c" },
  plugins: {
    FirebaseAuthentication: { skipNativeAuth: true, providers: ["google.com"] },
  },
};

export default config;
