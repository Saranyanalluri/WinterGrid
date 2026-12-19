/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_DEMO_IDENTITIES?: string;
}

declare module "leaflet" {
  const leaflet: import("./leaflet").Leaflet;
  export default leaflet;
}
