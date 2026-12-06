function resolveAppearance(preferences, appearance = {}) {
  const {name,mode,palettes = {}} = appearance;
  const palette = Object.hasOwn(palettes,preferences.palette) ? preferences.palette : 'hub';
  const theme = preferences.theme === 'contrast' ? 'contrast' :
    preferences.theme === 'light' || (preferences.theme === 'hub' && mode === 'light') ? 'light' : 'dark';
  const tones = theme === 'contrast' ? null : palettes[palette === 'hub' ? name : palette]?.[theme];
  const accent = tones?.accent || {dark:'#a6c6f8',light:'#24567f',contrast:'#ffffff'}[theme];
  return {palette,theme,tones,accent};
}

module.exports = { resolveAppearance };
