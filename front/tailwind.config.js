/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        linear: {
          bg: "#08090a",
          card: "#0f1015",
          "card-hover": "#14161f",
          border: "rgba(255, 255, 255, 0.08)",
          "border-subtle": "rgba(255, 255, 255, 0.05)",
          "border-focus": "rgba(255, 255, 255, 0.16)",
          text: "#F7F8F8",
          secondary: "#8A8F98",
          muted: "#62666D",
          purple: "#5E6AD2",
          "purple-hover": "#6875F5",
          "purple-glow": "rgba(94, 106, 210, 0.25)",
        },
      },
      fontFamily: {
        sans: [
          'Inter',
          '-apple-system',
          'BlinkMacSystemFont',
          '"Segoe UI"',
          'Roboto',
          'sans-serif',
        ],
        mono: ['SFMono-Regular', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
      },
      backgroundImage: {
        'glow-radial': 'radial-gradient(ellipse 80% 50% at 50% -20%, rgba(120, 119, 198, 0.25), rgba(255, 255, 255, 0))',
        'glow-bottom': 'radial-gradient(ellipse 60% 40% at 50% 120%, rgba(94, 106, 210, 0.2), rgba(0, 0, 0, 0))',
      },
    },
  },
  plugins: [],
}
