// Tailwind config for the dashboard (v0.12). Every colour resolves through the CSS tokens
// declared in index.html's <style>, so one class is readable in both themes.
// Rebuild: python build_css.py  (needs node; installs tailwindcss@3 into a temp dir)
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;
const scale = (p, stops) => Object.fromEntries(stops.map(s => [s, v(`${p}-${s}`)]));
module.exports = {
  content: ['./index.html'],
  theme: { extend: {
    fontFamily: { sans: ['Geist', 'Segoe UI Variable', 'Segoe UI', 'system-ui', 'sans-serif'],
                  mono: ['Geist Mono', 'Cascadia Mono', 'SF Mono', 'Menlo', 'Consolas', 'monospace'] },
    colors: {
      ink: scale('ink', [100,200,300,400,500,600,700,800,900]),
      warm: scale('warm', [200,300,400,500]),
      green: scale('green', [300,400,500]), red: scale('red', [300,400,500]),
      purple: scale('purple', [300,400,500]), blue: scale('blue', [300,400,500]),
      amber: { 400: v('warm-400'), 500: v('warm-500') },
    },
  } },
};
