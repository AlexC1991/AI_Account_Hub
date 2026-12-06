const assert = require('node:assert/strict');
const { once } = require('node:events');
const fs = require('node:fs/promises');
const path = require('node:path');
const { _electron } = require(process.env.HUB_PLAYWRIGHT_DRIVER);

async function verify() {
  const [executable, userData, capture] = process.argv.slice(2);
  const launcher = path.join(path.dirname(userData),'launcher');
  assert.equal(process.env.AI_HUB_LAUNCHER_ROOT,launcher,'Run this against the isolated Accounts fixture.');
  const settingsPath = path.join(launcher,'ai-hub-calendar-settings.json');
  const profilesPath = path.join(launcher,'profiles.json');
  const legacySettings = JSON.parse(await fs.readFile(settingsPath,'utf8'));
  const profiles = JSON.parse(await fs.readFile(profilesPath,'utf8'));
  profiles.find((row) => row.id === 'broken').lastLimitsError = 'Fixture quota is unavailable';
  await fs.writeFile(settingsPath,JSON.stringify({...legacySettings,trayWidgetWidth:'300',trayNextAccounts:'3'}));
  await fs.writeFile(profilesPath,JSON.stringify(profiles));
  const electron = await _electron.launch({
    executablePath:executable,
    args:[...(process.env.HUB_DEV_APP ? [process.env.HUB_DEV_APP] : []), '--user-data-dir=' + userData],
    env:process.env
  });
  const processHandle = electron.process();
  const menu = (id) => electron.evaluate(({Menu},menuId) => {
    Menu.getApplicationMenu().getMenuItemById(menuId).click();
  },id);
  const windows = () => electron.evaluate(({BrowserWindow}) =>
    BrowserWindow.getAllWindows().map((item) => [item.webContents.getURL().split('/').at(-1),item.isVisible()]).sort());
  try {
    const dashboard = await electron.firstWindow();
    await dashboard.getByText('Ready.',{exact:true}).waitFor();
    const markColor = (page) => page.locator('.hub-mark').evaluate((element) => getComputedStyle(element).backgroundColor);
    const initialColor = await markColor(dashboard);
    await dashboard.locator('#customize').click();
    await dashboard.locator('#pref-palette').selectOption('Warm Carbon');
    await dashboard.waitForFunction((color) =>
      getComputedStyle(document.querySelector('.hub-mark')).backgroundColor !== color,initialColor);
    await dashboard.locator('#settings-dialog').getByRole('button',{name:'Done',exact:true}).click();

    await electron.evaluate(({BrowserWindow}) =>
      BrowserWindow.getAllWindows().find((item) => item.webContents.getURL().endsWith('/index.html')).minimize());
    assert.deepEqual(await windows(),[['index.html',false]]);
    const opened = electron.waitForEvent('window');
    await menu('best-next');
    const panel = await opened;
    const best = panel.locator('.tray-best');
    await panel.getByRole('heading',{name:'Best account now',exact:true}).waitFor();
    const dashboardColor = await markColor(dashboard);
    await panel.waitForFunction((color) =>
      getComputedStyle(document.querySelector('.hub-mark')).backgroundColor === color,dashboardColor);
    await panel.getByRole('button',{name:'Refresh',exact:true}).click();
    const switchOpen = panel.getByRole('button',{name:'Switch & open',exact:true});
    await switchOpen.waitFor({timeout:35_000});
    await panel.waitForFunction(() => !document.querySelector('#tray-switch').disabled,null,{polling:100});
    await best.getByText('Working Codex',{exact:true}).waitFor();
    await best.getByText('97%',{exact:true}).waitFor();
    await best.getByText('80%',{exact:true}).waitFor();
    assert.equal(await panel.locator('.tray-option').count(),1);
    await panel.getByRole('button',{name:/Unavailable Codex/}).click();
    await best.getByText('Unavailable Codex',{exact:true}).waitFor();
    assert.equal(await best.getByRole('button',{name:'Unavailable',exact:true}).isDisabled(),true);
    assert.deepEqual(await windows(),[['index.html',false],['tray.html',true]]);
    await panel.getByRole('button',{name:'Refresh',exact:true}).click();
    await panel.waitForFunction(() => !document.querySelector('#tray-refresh').disabled,null,{polling:100});
    await best.getByText('Unavailable Codex',{exact:true}).waitFor();

    await panel.keyboard.press('Escape');
    assert.deepEqual(await windows(),[['index.html',false],['tray.html',false]]);
    await menu('best-next');
    await best.getByText('Working Codex',{exact:true}).waitFor();
    const restored = panel.getByRole('button',{name:'Open dashboard',exact:true});
    await restored.click();
    assert.deepEqual(await windows(),[['index.html',true],['tray.html',false]]);

    await menu('tray-widget-settings');
    const settings = dashboard.getByRole('dialog',{name:'Best Next widget'});
    await settings.waitFor();
    assert.equal(await settings.getByLabel('Popup width').inputValue(),'300');
    assert.equal(await settings.getByLabel('Next options').inputValue(),'3');
    assert.equal(await settings.getByRole('checkbox',{name:'Hidden Codex'}).count(),0);
    const provider = settings.getByRole('checkbox',{name:'OpenAI Codex (2)',exact:true});
    const alternate = settings.getByRole('checkbox',{name:'Unavailable Codex',exact:true});
    await alternate.uncheck();
    await provider.uncheck();
    assert.equal(await alternate.isDisabled(),true);
    await provider.check();
    assert.equal(await alternate.isChecked(),false);
    await settings.getByRole('button',{name:'Reset defaults'}).click();
    assert.equal(await alternate.isChecked(),true);
    await settings.getByRole('button',{name:'Cancel'}).click();
    await menu('tray-widget-settings');
    assert.equal(await settings.getByLabel('Popup width').inputValue(),'300');
    if (capture) await settings.screenshot({path:path.join(capture,'electron-widget-settings.png')});
    await settings.getByLabel('Popup width').selectOption('360');
    await alternate.uncheck();
    await settings.getByRole('button',{name:'Save',exact:true}).click();
    await settings.waitFor({state:'hidden'});

    await electron.evaluate(({BrowserWindow}) =>
      BrowserWindow.getAllWindows().find((item) => item.webContents.getURL().endsWith('/index.html')).close());
    await menu('best-next');
    await panel.waitForFunction(() => innerWidth === 360,null,{polling:100});
    assert.equal(await panel.locator('.tray-option').count(),0);
    assert.deepEqual(await windows(),[['index.html',false],['tray.html',true]]);

    const fixture = await dashboard.evaluate(() => window.hub.provider({command:'read'}));
    assert.equal(fixture.ok,true);
    await electron.evaluate(({ipcMain},read) => {
      ipcMain.removeHandler('provider');
      ipcMain.handle('provider',(_event,request) => {
        if (request.command === 'read') return read;
        if (request.command === 'action') {
          globalThis.fixtureTrayAction = request;
          return {ok:true,data:{results:[{ok:true,message:'Fixture provider opened'}]}};
        }
        throw new Error('Unexpected fixture operation');
      });
    },fixture);
    await switchOpen.click();
    await dashboard.getByText('Fixture provider opened',{exact:true}).waitFor({state:'attached'});
    assert.deepEqual(await electron.evaluate(() => globalThis.fixtureTrayAction),
      {command:'action',id:'good',action:'desktop',includeHidden:false});
    assert.deepEqual(await windows(),[['index.html',false],['tray.html',false]]);

    const exited = once(processHandle,'exit');
    await electron.evaluate(({app}) => { setTimeout(() => app.quit(),0); });
    const [exitCode] = await exited;
    assert.equal(exitCode,0);
    console.log('Windows tray passed minimize and close, refresh, ranking, selection, widget preferences, desktop action dispatch, dashboard restore and exit.');
  } catch (error) {
    for (const page of electron.windows()) {
      const selector = page.url().endsWith('/tray.html') ? '.tray-panel' : '#notice';
      console.error(selector, await page.locator(selector).innerText({timeout:2_000}).catch(() => 'unavailable'));
    }
    throw error;
  } finally {
    if (processHandle.exitCode === null) await electron.close();
  }
}

verify().catch((error) => { console.error(error); process.exitCode = 1; });
