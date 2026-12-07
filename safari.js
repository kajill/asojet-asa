// This function runs inside the active Apple Ads page.
async function fetchScores({app_id: adamId, country, keywords: batch}) {
  if (location.origin !== 'https://app-ads.apple.com') throw new Error('Открой вкладку Apple Ads.');
  const normalize = term => term.normalize('NFC').trim().replace(/\s+/gu, ' ').toLowerCase();
  const scores = new Map();
  const query = `query getKeywordPopularitiesGql($adamId: String!, $storefronts: [String!]!, $keywordTerms: [String!]!) {
    recommendationV2 {
      getKeywordPopularities(adamId: $adamId, storefronts: $storefronts, keywordTerms: $keywordTerms) {
        name popularity
      }
    }
  }`;
  const requested = new Set(batch.map(normalize));
  const response = await fetch('/reporting/graphql', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      operationName: 'getKeywordPopularitiesGql',
      query,
      variables: { adamId, storefronts: [country], keywordTerms: batch }
    })
  });
  if (response.status === 401 || response.status === 403) {
    throw new Error('Проверь, что ты вошёл в Apple Ads и у тебя есть доступ к приложению.');
  }
  if (response.status === 429) throw new Error('Apple Ads ограничил запросы. Попробуй позже.');
  if (!response.ok) throw new Error(`Apple Ads вернул HTTP ${response.status}.`);
  const reply = await response.json();
  if (reply.errors?.length) throw new Error('Apple Ads вернул ошибку запроса Popularity.');
  const rows = reply.data?.recommendationV2?.getKeywordPopularities;
  if (!Array.isArray(rows)) throw new Error('Apple Ads вернул ответ неожиданного формата.');
  for (const { name, popularity } of rows) {
    if (typeof name !== 'string' || popularity == null) continue;
    const key = normalize(name);
    if (!requested.has(key)) continue;
    if (!Number.isInteger(popularity) || popularity < 0 || popularity > 100) {
      throw new Error('Неожиданный балл Popularity в ответе Apple.');
    }
    if (scores.has(key) && scores.get(key) !== popularity) {
      throw new Error('Apple Ads вернул разные числа для одной фразы.');
    }
    scores.set(key, popularity);
  }
  return {scores: [...scores]};
}

// The rest runs locally in macOS JavaScript for Automation.
function run(argv) {
  ObjC.import('Foundation');
  const input = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
  const payload = JSON.parse(ObjC.unwrap($.NSString.alloc.initWithDataEncoding(input, $.NSUTF8StringEncoding)));
  const ui = Application.currentApplication();
  ui.includeStandardAdditions = true;

  if (argv[0] === 'message') {
    ui.displayDialog(payload, {withTitle: 'Apple Ads Popularity', buttons: ['OK'], defaultButton: 'OK'});
    return 'null';
  }
  if (argv[0] === 'choose') {
    const labels = payload.map(app => app.name + ' · ' + app.id);
    const chosen = ui.chooseFromList(labels, {withTitle: 'Apple Ads Popularity', withPrompt: 'Приложение из ASO Jet'});
    if (!chosen) return 'null';
    const app = payload[labels.indexOf(chosen[0])];
    if (!app.countries.length) {
      ui.displayAlert('В ASO Jet у приложения нет стран.');
      return 'null';
    }
    const countries = app.countries.map(code => {
      const name = ObjC.unwrap($.NSLocale.currentLocale.localizedStringForCountryCode(code));
      return name ? name + ' · ' + code : code;
    });
    const markets = ui.chooseFromList(countries, {
      withTitle: app.name, withPrompt: 'Выбери страны. Удерживай ⌘ для выбора нескольких.',
      multipleSelectionsAllowed: true
    });
    if (!markets || !markets.length) return 'null';
    return JSON.stringify({id: app.id, countries: markets.map(label => app.countries[countries.indexOf(label)])});
  }
  const safari = Application('com.apple.Safari');
  if (!safari.windows.length) throw new Error('Открой кабинет Apple Ads в Safari.');
  const tab = safari.windows[0].currentTab();
  if (!/^https:\/\/app-ads\.apple\.com\//.test(tab.url())) throw new Error('Запусти службу на вкладке Apple Ads.');
  // Safari returns synchronously from doJavaScript. Keep the pending response only in page memory.
  const key = JSON.stringify('asojet_' + ObjC.unwrap($.NSUUID.UUID.UUIDString));
  const options = {in: tab};
  const guard = "if (location.origin !== 'https://app-ads.apple.com') throw Error('Вкладка Apple Ads сменилась.');";
  const script = guard + '(() => { const key = ' + key + '; window[key] = null;' +
    'const done = value => { if (Object.hasOwn(window, key)) window[key] = JSON.stringify(value); };' +
    '(' + fetchScores.toString() + ')(' + JSON.stringify(payload) +
    ').then(done, error => done({error: String(error.message)})); })(); true;';
  safari.doJavaScript(script, options);
  try {
    const until = Date.now() + 45000;
    while (Date.now() < until) {
      const value = safari.doJavaScript(guard + 'if (!Object.hasOwn(window,' + key +
        ')) throw Error("Страница Apple Ads сменилась."); window[' + key + '] || "";', options);
      if (value) return value;
      delay(0.25);
    }
    throw new Error('Apple Ads не ответил за 45 секунд.');
  } finally {
    try { safari.doJavaScript(guard + 'delete window[' + key + '];', options); } catch (_) {}
  }
}
