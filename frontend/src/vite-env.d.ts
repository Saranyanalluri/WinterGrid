/// <reference types="vite/client" />

declare module "leaflet" {
  const leaflet: import("./leaflet").Leaflet;
  export default leaflet;
}
