/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        eb: {
          bg: '#090C0B',
          bgAlt: '#101513',
          panel: '#151C19',
          elevated: '#1B2420',
          border: '#29332D',
          text: '#E8EEE9',
          textSec: '#929E96',
          muted: '#59675F',
          signal: '#B8F36B',
          verified: '#70D69B',
          amber: '#E9B45C',
          red: '#F16B68',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['IBM Plex Mono', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
};
