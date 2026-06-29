import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "dev.clideck.mobile",
  appName: "CliDeck",
  webDir: "dist",
  server: {
    androidScheme: "http",
  },
};

export default config;
