import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    env: { VITE_API_BASE_URL: "" },
    unstubEnvs: true,
  },
});
