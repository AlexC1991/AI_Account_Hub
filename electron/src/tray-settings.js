import { $, providerName } from './view.js';
import { normalizeWidget, widgetToggles } from './tray-model.cjs';

export class TraySettings {
  constructor(hub) {
    this.hub = hub;
    this.dialog = $('tray-settings-dialog');
    this.form = $('tray-settings-form');
    const toggles = $('tray-toggles');
    for (const [name,label] of Object.entries(widgetToggles)) toggles.append(this.checkbox(name,label));
    $('tray-defaults').onclick = () => this.fill(normalizeWidget());
    this.form.onsubmit = (event) => { event.preventDefault(); this.save(); };
  }

  checkbox(name,text,value = 'on') {
    const label = document.createElement('label');
    label.className = 'check';
    const input = document.createElement('input');
    Object.assign(input,{type:'checkbox',name,value});
    label.append(input,document.createTextNode(text));
    return label;
  }

  async open() {
    if (this.dialog.open) return;
    const response = await window.hub.preferences();
    if (!response.ok) return this.hub.notice(response.error,true);
    if (this.dialog.open) return;
    $('settings-dialog').close();
    this.fill(response.data.trayWidget);
    this.dialog.showModal();
  }

  fill(widget) {
    this.prior = widget;
    for (const name of ['trayWidgetWidth','trayNextAccounts']) this.form.elements[name].value = widget[name];
    for (const name of Object.keys(widgetToggles)) this.form.elements[name].checked = widget[name];
    $('tray-save-error').hidden = true;
    const groups = new Map();
    const accounts = this.hub.data.profiles.filter((row) => !row.hidden).sort((a,b) =>
      providerName(a.provider).localeCompare(providerName(b.provider)) || a.name.localeCompare(b.name));
    for (const row of accounts) {
      if (!groups.has(row.provider)) groups.set(row.provider,[]);
      groups.get(row.provider).push(row);
    }
    const visibility = $('tray-visibility');
    visibility.replaceChildren();
    if (!groups.size) visibility.textContent = 'No accounts have been added yet.';
    for (const [provider,rows] of groups) {
      const group = document.createElement('fieldset');
      const heading = document.createElement('legend');
      const providerChoice = this.checkbox('provider',providerName(provider) + ' (' + rows.length + ')',provider);
      providerChoice.classList.add('tray-provider');
      const toggle = providerChoice.firstElementChild;
      toggle.checked = !widget.trayExcludedProviders.includes(provider);
      heading.append(providerChoice);
      group.append(heading);
      for (const row of rows) {
        const accountChoice = this.checkbox('account',row.name,row.id);
        accountChoice.classList.add('tray-profile');
        accountChoice.title = providerName(provider) + (row.plan ? ' | ' + row.plan : '');
        accountChoice.firstElementChild.checked = !widget.trayExcludedAccounts.includes(row.id);
        group.append(accountChoice);
      }
      group.disabled = !toggle.checked;
      toggle.onchange = () => { group.disabled = !toggle.checked; };
      visibility.append(group);
    }
  }

  async save() {
    const button = $('tray-save');
    if (button.disabled) return;
    button.disabled = true;
    try {
      const excluded = (name,prior) => {
        const inputs = [...this.form.querySelectorAll('input[name="' + name + '"]')];
        return [...(prior || []).filter((value) => !inputs.some((input) => input.value === value)),
          ...inputs.filter((input) => !input.checked).map((input) => input.value)];
      };
      const widget = {
        trayWidgetWidth:Number(this.form.elements.trayWidgetWidth.value),
        trayNextAccounts:Number(this.form.elements.trayNextAccounts.value),
        ...Object.fromEntries(Object.keys(widgetToggles).map((name) => [name,this.form.elements[name].checked])),
        trayExcludedProviders:excluded('provider',this.prior?.trayExcludedProviders),
        trayExcludedAccounts:excluded('account',this.prior?.trayExcludedAccounts)
      };
      const result = await this.hub.setPreferences({trayWidget:widget});
      if (!result.ok) throw new Error(result.error);
      this.dialog.close();
    } catch (error) {
      $('tray-save-error').textContent = error.message;
      $('tray-save-error').hidden = false;
    } finally {
      button.disabled = false;
    }
  }
}
