import {byId, el} from './dom.js';
import {opName} from './words.js';

export function mountTrack(events, onSelect) {
  byId('track-count').textContent = `${events.length} 条命令`;
  const buttons = [null, ...events].map((event, index) => {
    const button = el('button');
    const id = event?.command.id;
    const content = el('span', event ? opName[event.command.op] : '初始映像');
    if (id) content.append(el('span', id, 'event-id src'));
    const lost = event?.effects.lost.length ?? 0;
    const stable = event?.effects.commits.length ?? 0;
    button.append(el('span', String(index).padStart(2, '0'), 'seq'), content,
      el('span', lost ? `遗失 ${lost}` : stable ? `落稳 ${stable}` : '', 'outcome'));
    button.addEventListener('click', () => onSelect(index));
    return button;
  });
  byId('track').replaceChildren(...buttons);
  return selected => buttons.forEach((button, index) => button.setAttribute('aria-pressed', index === selected));
}
