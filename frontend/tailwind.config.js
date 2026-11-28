/** Tokens: light grey page, white cards, deep-green accent and orange highlight (inspired by Arihant Capital's
 * public site palette), direction colours with +/- signs so colour is never the only cue. */
/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    colors: {
      transparent: "transparent",
      current: "currentColor",
      paper: "#F5F5F5",
      surface: "#FFFFFF",
      white: "#FFFFFF",
      ink: "#2B2B2B",
      muted: "#666666",
      faint: "#8C8C8C",
      line: "#DDDDDD",
      wash: "#EEEEEE",
      accent: { DEFAULT: "#2E9A45", soft: "#E9F6EC", strong: "#23793A" },
      up: { DEFAULT: "#1E8E3E", soft: "#E6F4EA" },
      down: { DEFAULT: "#D0342C", soft: "#FCE8E6" },
      brand: { DEFAULT: "#F29926", strong: "#D97F0A", soft: "#FEF3E2" },
      header: "#2E9A45",
      warn: { DEFAULT: "#B26A00", soft: "#FEF3E2" },
    },
    fontFamily: {
      sans: ['"Jost"', "system-ui", "sans-serif"],
      mono: ['"IBM Plex Mono"', "ui-monospace", "monospace"],
      serif: ['"Jost"', "system-ui", "sans-serif"],
    },
    fontSize: {
      xs: ["12px", "16px"],
      sm: ["13px", "18px"],
      base: ["16px", "24px"],
      md: ["14px", "20px"],
      lg: ["20px", "26px"],
      xl: ["24px", "30px"],
      "2xl": ["32px", "38px"],
    },
    borderRadius: { none: "0", DEFAULT: "6px", full: "9999px" },
    extend: { maxWidth: { app: "1320px" }, boxShadow: { card: "1px 1px 10px #DDDDDD" } },
  },
  plugins: [],
};
