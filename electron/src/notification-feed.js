import { $ } from './view.js';
import { cardHtml, wireAvatars, tickCountdowns } from './notify-card.js';

const SHOWN = 1;

/** An "Update available" or "Update ready to install" card. */
const isUpdate = (entry) => Boolean(entry?.card) && (entry.card.status === 'Update' || /^Update (available|ready)/.test(entry.title || ''));

/** The sidebar's Notifications section: the latest cards, drawn like the Windows cards, with working buttons. */
export class NotificationFeed {
  constructor(hub) {
    this.hub = hub;
    this.cards = [];
    $('notification-feed-clear').onclick = async () => this.render((await window.hub.notificationHistory('clear')).data);
    $('notification-feed').addEventListener('click', (event) => this.click(event));
    window.hub.onNotificationHistory(() => this.load());
    setInterval(() => tickCountdowns($('notification-feed')), 1000);
    this.load();
  }

  async load() {
    try { this.render((await window.hub.notificationHistory()).data); }
    catch { /* the list stays as it was */ }
  }

  render(history) {
    // Only an update shows in the app; account notifications are for Windows only.
    this.cards = (Array.isArray(history) ? history : []).filter(isUpdate).slice(0, SHOWN);
    const feed = $('notification-feed');
    feed.closest('section').hidden = !this.cards.length;
    $('notification-feed-clear').hidden = true;
    feed.innerHTML = this.cards.map((entry, index) =>
      '<div data-card="' + index + '">' + cardHtml(entry.card, {mode:'feed', at:entry.at}) + '</div>').join('');
    wireAvatars(feed);
  }

  click(event) {
    const holder = event.target.closest('[data-card]');
    const entry = holder && this.cards[Number(holder.dataset.card)];
    if (!entry) return;
    const button = event.target.closest('[data-button]');
    if (button) {
      const action = entry.card.buttons?.[Number(button.dataset.button)]?.action;
      // Later takes the card off the list; anything else runs.
      if (action?.type === 'dismiss') window.hub.notificationHistory({forget:entry.at}).then((reply) => this.render(reply.data));
      else if (action) window.hub.notificationAction(action);
      return;
    }
    if (entry.card.profileId) this.hub.openNotificationAccount(entry.card.profileId);
  }
}
