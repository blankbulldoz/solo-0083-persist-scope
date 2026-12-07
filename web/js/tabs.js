import {byId} from './dom.js';

export function bindTabs() {
  const names = ['replay', 'compare', 'reduce'];
  function select(name) {
    for (const key of names) {
      const active = key === name;
      byId('tab-' + key).setAttribute('aria-selected', active);
      byId('tab-' + key).tabIndex = active ? 0 : -1;
      byId(key + '-panel').hidden = !active;
    }
  }
  names.forEach((name, index) => {
    const tab = byId('tab-' + name);
    tab.addEventListener('click', () => select(name));
    tab.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const next = names[event.key === 'Home' ? 0
        : event.key === 'End' ? names.length - 1
        : (index + (event.key === 'ArrowRight' ? 1 : names.length - 1)) % names.length];
      select(next);
      byId('tab-' + next).focus();
    });
  });
}
