/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        secondary: {
          DEFAULT: 'hsl(210 40% 96.1%)',
          foreground: 'hsl(222.2 47.4% 11.2%)',
        },
        primary: {
          DEFAULT: 'hsl(222.2 47.4% 11.2%)',
          foreground: 'hsl(210 40% 98%)',
        },
        muted: {
          DEFAULT: 'hsl(210 40% 96.1%)',
          foreground: 'hsl(215.4 16.3% 46.9%)',
        },
        accent: {
          DEFAULT: 'hsl(210 40% 96.1%)',
          foreground: 'hsl(222.2 47.4% 11.2%)',
        },
        destructive: {
          DEFAULT: 'hsl(0 84.2% 60.2%)',
          foreground: 'hsl(210 40% 98%)',
        },
        foreground: 'hsl(222.2 84% 4.9%)',
        border: 'hsl(214.3 31.8% 91.4%)',
        input: 'hsl(214.3 31.8% 91.4%)',
        ring: 'hsl(222.2 84% 4.9%)',
        'status-normal': 'hsl(142.1, 76.2%, 36.1%)',
        'status-warn': 'hsl(38.9, 92.3%, 50.0%)',
        'status-danger': 'hsl(0, 84.2%, 60.2%)',
        'status-normal-bg': 'hsl(142.1, 70.6%, 95.3%)',
        'status-warn-bg': 'hsl(47.9, 95.8%, 95.5%)',
        'status-danger-bg': 'hsl(0, 85.7%, 97.3%)',
      },
      keyframes: {
        'modal-in': {
          '0%': { opacity: '0', transform: 'translateY(20px) scale(0.95)' },
          '100%': { opacity: '1', transform: 'translateY(0) scale(1)' },
        },
        'modal-out': {
          '0%': { opacity: '1', transform: 'translateY(0) scale(1)' },
          '100%': { opacity: '0', transform: 'translateY(20px) scale(0.95)' },
        },
        'overlay-in': {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        'overlay-out': {
          '0%': { opacity: '1' },
          '100%': { opacity: '0' },
        },
        'toast-in': {
          '0%': { opacity: '0', transform: 'translateY(100%)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'toast-out': {
          '0%': { opacity: '1', transform: 'translateY(0)' },
          '100%': { opacity: '0', transform: 'translateY(100%)' },
        },
      },
      animation: {
        'modal-in': 'modal-in 0.2s ease-out forwards',
        'modal-out': 'modal-out 0.2s ease-in forwards',
        'overlay-in': 'overlay-in 0.2s ease-out forwards',
        'overlay-out': 'overlay-out 0.2s ease-in forwards',
        'toast-in': 'toast-in 0.3s cubic-bezier(0.21, 1.02, 0.73, 1) forwards',
        'toast-out': 'toast-out 0.3s cubic-bezier(0.25, 0, 0.5, 1) forwards',
      }
    },
  },
  plugins: [],
}
