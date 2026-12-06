/**
 * Design tokens. Every colour is a CSS variable defined once in src/index.css (red-and-white identity), so components
 * never hardcode hex values. ok / warn / err are functional status colours, not a second brand palette.
 */
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;

export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        primary: { DEFAULT: v('primary'), dark: v('primary-dark'), light: v('primary-light'), soft: v('primary-soft'), tint: v('primary-tint') },
        canvas: v('canvas'),     // application background
        warm: v('warm'),         // warm white (sign-in background, subtle highlights)
        line: v('line'),         // borders and dividers
        ink: v('ink'),           // primary text
        mute: v('mute'),         // secondary text
        ok: { DEFAULT: v('ok'), soft: v('ok-soft') },
        warn: { DEFAULT: v('warn'), soft: v('warn-soft') },
        err: { DEFAULT: v('err'), soft: v('err-soft') },
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', 'sans-serif'],
      },
    },
  },
  plugins: [],
};
