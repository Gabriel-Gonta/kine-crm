import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5174,
    proxy: {
      "/admin/api": {
        target: "http://127.0.0.1:8080",
        changeOrigin: true,
      },
      // Démo locale uniquement : simulateur de messages WhatsApp (page /demo/)
      "/webhooks": {
        target: "http://127.0.0.1:8080",
        changeOrigin: true,
      },
    },
  },
});
