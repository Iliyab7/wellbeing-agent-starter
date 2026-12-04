const FITBIT = Object.freeze({
  tab: 'Fitbit',
  base: 'https://health.googleapis.com/v4/users/me/dataTypes/',
  family: 'users/me/dataSourceFamilies/google-wearables',
});

const HEADERS = [
  'Date', 'Steps', 'Sleep (min)', 'Deep sleep (min)', 'REM sleep (min)',
  'Resting HR (bpm)', 'HRV (ms)', 'SpO2 (%)', 'Workouts', 'Workout time (min)',
  'Day status', 'Fetched at (UTC)', 'Steps (all Google Health sources)',
];

const METRICS = [
  { type: 'steps', field: 'steps', mode: 'rollup', columns: [1] },
  { type: 'sleep', field: 'sleep', filter: 'interval.civil_end_time', columns: [2, 3, 4], mode: 'sleep' },
  { type: 'daily-resting-heart-rate', field: 'dailyRestingHeartRate', filter: 'date', value: 'beatsPerMinute', columns: [5] },
  { type: 'daily-heart-rate-variability', field: 'dailyHeartRateVariability', filter: 'date', value: 'averageHeartRateVariabilityMilliseconds', columns: [6] },
  { type: 'daily-oxygen-saturation', field: 'dailyOxygenSaturation', filter: 'date', value: 'averagePercentage', columns: [7] },
  { type: 'exercise', field: 'exercise', filter: 'interval.civil_start_time', columns: [8, 9], mode: 'exercise' },
  { type: 'steps', field: 'steps', mode: 'rollup', columns: [12], name: 'steps (all sources)',
    family: 'users/me/dataSourceFamilies/all-sources' },
];

const HEALTH_SCOPES = [
  'https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly',
  'https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly',
  'https://www.googleapis.com/auth/googlehealth.sleep.readonly',
];

function prepareFitbitAuthorization() {
  assertOwner_();
  const props = PropertiesService.getUserProperties();
  const nonce = Utilities.getUuid();
  const verifier = Utilities.getUuid().replace(/-/g, '') + Utilities.getUuid().replace(/-/g, '');
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, verifier);
  props.setProperty('healthOAuthPending', JSON.stringify({ nonce, verifier }));
  const state = ScriptApp.newStateToken().withMethod('fitbitAuthorizationCallback')
    .withArgument('nonce', nonce).withTimeout(600).createToken();
  const params = {
    client_id: healthClient_().client_id, redirect_uri: fitbitRedirect_(),
    response_type: 'code', access_type: 'offline', prompt: 'consent',
    include_granted_scopes: 'false', login_hint: ownerEmail_(),
    scope: HEALTH_SCOPES.join(' '), state,
    code_challenge: Utilities.base64EncodeWebSafe(digest).replace(/=+$/, ''),
    code_challenge_method: 'S256',
  };
  const query = Object.entries(params).map(([name, value]) => name + '=' + encodeURIComponent(value)).join('&');
  console.log('Authorize Fitbit: https://accounts.google.com/o/oauth2/v2/auth?' + query);
}

function fitbitAuthorizationCallback(event) {
  assertOwner_();
  const props = PropertiesService.getUserProperties();
  const pending = JSON.parse(props.getProperty('healthOAuthPending') || 'null');
  if (!pending || event.parameter.nonce !== pending.nonce || !event.parameter.code) {
    return HtmlService.createHtmlOutput('Authorization was canceled or expired. Run the setup again.');
  }
  props.deleteProperty('healthOAuthPending');
  const token = healthTokenRequest_({
    grant_type: 'authorization_code', code: event.parameter.code,
    redirect_uri: fitbitRedirect_(), code_verifier: pending.verifier,
  });
  const accepted = (token.scope || '').split(' ').filter(Boolean);
  if (!token.refresh_token || !accepted.length ||
      accepted.some(scope => !HEALTH_SCOPES.includes(scope))) {
    throw new Error('Google did not return a scoped offline connection.');
  }
  props.setProperty('healthRefreshToken', token.refresh_token);
  return HtmlService.createHtmlOutput('Google Health authorization saved. Return to Apps Script and run installFitbitSync.');
}

function completeFitbitAuthorization() {
  assertOwner_();
  const launch = PropertiesService.getUserProperties();
  const pending = JSON.parse(launch.getProperty('healthOAuthPending') || 'null');
  const script = PropertiesService.getScriptProperties();
  const code = script.getProperty('healthOAuthCode');
  script.deleteProperty('healthOAuthCode');
  if (!pending || !code) throw new Error('Pending Fitbit authorization not found.');
  fitbitAuthorizationCallback({ parameter: { nonce: pending.nonce, code } });
  console.log('Google Health authorization saved.');
}

function fitbitRedirect_() {
  return 'https://script.google.com/macros/d/' + ScriptApp.getScriptId() + '/usercallback';
}

function healthClient_() {
  const config = JSON.parse(PropertiesService.getScriptProperties().getProperty('healthOAuthClient') || 'null');
  if (!config?.client_id || !config.client_secret) {
    throw Object.assign(new Error('Google Health OAuth client not configured.'), { safeCode: 'OAUTH_CLIENT_REQUIRED' });
  }
  return { client_id: config.client_id, client_secret: config.client_secret };
}

function healthAccessToken_() {
  const props = PropertiesService.getUserProperties();
  const refreshToken = props.getProperty('healthRefreshToken');
  if (!refreshToken) {
    throw Object.assign(new Error('Authorize Google Health first.'), { safeCode: 'HEALTH_AUTH_REQUIRED' });
  }
  return healthTokenRequest_({ grant_type: 'refresh_token', refresh_token: refreshToken }).access_token;
}

function healthTokenRequest_(fields) {
  const response = UrlFetchApp.fetch('https://oauth2.googleapis.com/token', {
    method: 'post', muteHttpExceptions: true, payload: { ...healthClient_(), ...fields },
  });
  if (response.getResponseCode() !== 200) {
    let reason = 'HTTP_' + response.getResponseCode();
    try {
      const error = JSON.parse(response.getContentText()).error;
      if (/^[a-z_]{3,48}$/.test(error)) reason = error.toUpperCase();
    } catch (error) {
      // Do not surface OAuth response bodies.
    }
    throw Object.assign(new Error('Google Health token exchange failed.'), { safeCode: 'OAUTH_' + reason });
  }
  return JSON.parse(response.getContentText());
}

function installFitbitSync() {
  assertOwner_();
  const result = runFitbitSync_(true);
  if (result === 'busy' || result === 'blocked') throw new Error('Review the Fitbit tab before installing.');
  if (!fitbitTriggers_().length) ScriptApp.newTrigger('syncFitbit').timeBased().everyHours(1).create();
  console.log('Fitbit installation: ' + result + '. Hourly trigger present.');
}

function syncFitbit() {
  assertOwner_();
  console.log('Fitbit sync: ' + runFitbitSync_());
}

function stopFitbitSync() {
  assertOwner_();
  fitbitTriggers_().forEach(trigger => ScriptApp.deleteTrigger(trigger));
  console.log('Fitbit hourly trigger removed.');
}

function fitbitTriggers_() {
  return ScriptApp.getProjectTriggers().filter(trigger => trigger.getHandlerFunction() === 'syncFitbit');
}

function assertOwner_() {
  if (Session.getEffectiveUser().getEmail().toLowerCase() !== ownerEmail_()) {
    throw new Error('Run using the designated Google account.');
  }
}

function runFitbitSync_(allowTabCreation = false) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return 'busy';
  try {
    const sheet = fitbitSheet_(allowTabCreation);
    const now = new Date();
    const today = Utilities.formatDate(now, Session.getScriptTimeZone(), 'yyyy-MM-dd');
    const end = addDays_(today, 1);
    const props = PropertiesService.getScriptProperties();
    const covered = props.getProperty('coveredThrough');
    const recent = addDays_(today, -6);
    const backfill = covered && covered < recent ? covered : null;
    const start = backfill || (covered ? recent : addDays_(today, -13));
    const windowEnd = backfill ? [addDays_(start, 14), end].sort()[0] : end;
    let token;
    try {
      token = healthAccessToken_();
      healthFetch_('https://health.googleapis.com/v4/users/me/identity', {
        headers: { Authorization: 'Bearer ' + token }, muteHttpExceptions: true,
      });
    } catch (error) {
      const code = error.safeCode || 'HEALTH_AUTH_ERROR';
      const waiting = code === 'HTTP_400_ACCOUNT_NOT_LINKED';
      sheet.getRange(1, 1, 2, 2).setValues([
        ['Fitbit via Google Health', waiting ? 'awaiting Google Health profile' : 'blocked'],
        ['Last attempt (UTC)', now.toISOString()],
      ]);
      sheet.getRange('B4').setValue(waiting ? code + ' | https://fitbit.google.com/auth/signup' : code);
      SpreadsheetApp.flush();
      return waiting ? 'awaiting Google Health profile' : 'blocked';
    }
    const includeAccountSteps = props.getProperty('fitbitIncludeAccountSteps') === 'true';
    const metrics = includeAccountSteps ? METRICS : METRICS.slice(0, -1);
    const pulled = metrics.map(metric => {
      try {
        return { metric, values: summarize_(metric, readMetric_(metric, start, windowEnd, token)) };
      } catch (error) {
        return { metric, error: error.safeCode || 'REQUEST_OR_SCHEMA_ERROR' };
      }
    });
    const successful = pulled.filter(item => item.values);
    const failed = pulled.filter(item => item.error);
    const old = sheet.getLastRow() > 5
      ? sheet.getRange(6, 1, sheet.getLastRow() - 5, HEADERS.length).getValues()
      : [];
    const merged = mergeDaily_(old, successful, start, windowEnd, today, now.toISOString());
    if (successful.length && merged.length) {
      const requiredRows = 5 + merged.length;
      if (requiredRows > sheet.getMaxRows()) sheet.insertRowsAfter(sheet.getMaxRows(), requiredRows - sheet.getMaxRows());
      sheet.getRange(6, 1, merged.length, 1).setNumberFormat('@');
      sheet.getRange(6, 1, merged.length, HEADERS.length).setValues(merged);
    }
    const status = !successful.length ? 'blocked' : failed.length ? 'partial' :
      merged.some(row => row[0] >= start && row[0] < windowEnd && hasDailyData_(row, includeAccountSteps))
        ? 'ok' : 'no data';
    const lastSuccess = failed.length ? sheet.getRange('B3').getDisplayValue() : now.toISOString();
    sheet.getRange(1, 1, 4, 2).setValues([
      ['Fitbit via Google Health', status],
      ['Last attempt (UTC)', now.toISOString()],
      ['Last full API success (UTC)', lastSuccess],
      ['Window / unavailable types', start + ' to ' + addDays_(windowEnd, -1) +
        (failed.length ? ' | ' + failed.map(item => (item.metric.name || item.metric.type) + ': ' + item.error).join(', ') : '')],
    ]);
    SpreadsheetApp.flush();
    if (!failed.length) {
      const completeThrough = [windowEnd, today].sort()[0];
      if (!covered || completeThrough > covered) props.setProperty('coveredThrough', completeThrough);
    }
    return status;
  } finally {
    lock.releaseLock();
  }
}

function ownerEmail_() {
  const owner = (PropertiesService.getScriptProperties().getProperty('fitbitOwnerEmail') || '').trim().toLowerCase();
  if (!owner) throw new Error('Set fitbitOwnerEmail in Script Properties.');
  return owner;
}

function fitbitSheet_(allowTabCreation) {
  const properties = PropertiesService.getScriptProperties();
  const destination = properties.getProperty('fitbitSpreadsheetId');
  if (!destination) throw new Error('Set fitbitSpreadsheetId in Script Properties.');
  const book = SpreadsheetApp.openById(destination);
  const knownTabId = properties.getProperty('managedFitbitTabId');
  if (knownTabId && knownTabId.split(':')[0] !== destination) {
    throw new Error('The saved Fitbit tab belongs to a different spreadsheet. Resolve the destination before syncing.');
  }
  let tab = knownTabId
    ? book.getSheets().find(sheet => sheet.getSheetId() === Number(knownTabId.split(':')[1]))
    : book.getSheetByName(FITBIT.tab);
  if (knownTabId && !tab) {
    throw new Error('The managed Fitbit tab was removed. Restore it or review the destination before syncing.');
  }
  if (!tab) {
    if (!allowTabCreation) throw new Error('Run installFitbitSync to create the managed Fitbit tab.');
    tab = book.insertSheet(FITBIT.tab);
    tab.getRange('A1').setValue('Fitbit via Google Health');
    tab.getRange(5, 1, 1, HEADERS.length).setValues([HEADERS])
      .setFontWeight('bold').setBackground('#e4f2ee');
    tab.setFrozenRows(5);
    tab.setColumnWidths(1, HEADERS.length, 132);
    tab.setColumnWidth(1, 200);
    tab.setColumnWidth(2, 220);
    tab.setColumnWidth(12, 208);
    tab.setColumnWidth(HEADERS.length, 224);
  }
  const headers = tab.getRange(5, 1, 1, HEADERS.length).getValues()[0];
  if (tab.getRange('A1').getValue() !== 'Fitbit via Google Health' ||
      headers.slice(0, -1).join('|') !== HEADERS.slice(0, -1).join('|') ||
      (headers.at(-1) && headers.at(-1) !== HEADERS.at(-1))) {
    throw new Error('The Fitbit sheet schema does not match the bridge.');
  }
  if (!headers.at(-1)) {
    tab.getRange(5, HEADERS.length).setValue(HEADERS.at(-1))
      .setFontWeight('bold').setBackground('#e4f2ee');
    tab.setColumnWidth(HEADERS.length, 224);
  }
  if (!knownTabId) properties.setProperty('managedFitbitTabId', destination + ':' + tab.getSheetId());
  return tab;
}

function readMetric_(metric, start, end, token) {
  const rollup = metric.mode === 'rollup';
  const base = FITBIT.base + metric.type + '/dataPoints:' + (rollup ? 'dailyRollUp' : 'reconcile');
  const filter = metric.type.replace(/-/g, '_') + '.' + metric.filter;
  const boundary = metric.filter === 'date' ? '' : 'T00:00:00';
  const expression = filter + ' >= "' + start + boundary + '" AND ' + filter + ' < "' + end + boundary + '"';
  const points = [];
  let pageToken = '';
  for (let page = 0; page < 25; page += 1) {
    const options = { headers: { Authorization: 'Bearer ' + token }, muteHttpExceptions: true };
    let url = base;
    if (rollup) {
      options.method = 'post';
      options.contentType = 'application/json';
      options.payload = JSON.stringify({
        range: { start: civilTime_(start), end: civilTime_(end) },
        windowSizeDays: 1, dataSourceFamily: metric.family || FITBIT.family, pageToken,
      });
    } else {
      url += '?dataSourceFamily=' + encodeURIComponent(FITBIT.family) + '&pageSize=25' +
        '&filter=' + encodeURIComponent(expression) + (pageToken ? '&pageToken=' + encodeURIComponent(pageToken) : '');
    }
    const result = healthFetch_(url, options);
    const batch = result[rollup ? 'rollupDataPoints' : 'dataPoints'] || [];
    if (!Array.isArray(batch)) throw new Error('Unexpected Google Health response.');
    points.push(...batch);
    if (!result.nextPageToken) return points;
    if (result.nextPageToken === pageToken) throw new Error('Repeated page cursor.');
    pageToken = result.nextPageToken;
  }
  throw new Error('Google Health response exceeded the page limit.');
}

function healthFetch_(url, options) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const response = UrlFetchApp.fetch(url, options);
    const status = response.getResponseCode();
    if (status === 200) return JSON.parse(response.getContentText());
    if (attempt < 2 && (status === 429 || status >= 500)) {
      Utilities.sleep(750 * (attempt + 1));
      continue;
    }
    let reason = '';
    try {
      const details = JSON.parse(response.getContentText()).error?.details || [];
      reason = details.find(detail => /^[A-Z_]{3,80}$/.test(detail.reason || ''))?.reason || '';
    } catch (error) {
      // Keep the response body and any user data out of logs.
    }
    throw Object.assign(new Error('Google Health request failed.'), {
      safeCode: 'HTTP_' + status + (reason ? '_' + reason : ''),
    });
  }
}

function summarize_(metric, points) {
  const values = new Map();
  const seen = new Set();
  for (const point of points) {
    const data = point[metric.field];
    if (!data) continue;
    const key = point.dataPointName || point.name;
    if (key && seen.has(key)) continue;
    if (key) seen.add(key);
    if (metric.mode === 'rollup') {
      addValues_(values, dateKey_(point.civilStartTime?.date), [number_(data.countSum)]);
    } else if (metric.mode === 'sleep') {
      const stages = data.summary?.stagesSummary || [];
      addValues_(values, sessionDate_(data.interval, 'end'), [
        number_(data.summary?.minutesAsleep),
        number_(stages.find(stage => stage.type === 'DEEP')?.minutes),
        number_(stages.find(stage => stage.type === 'REM')?.minutes),
      ]);
    } else if (metric.mode === 'exercise') {
      const seconds = /^([0-9]+(?:\.[0-9]+)?)s$/.exec(data.activeDuration || '')?.[1];
      addValues_(values, sessionDate_(data.interval, 'start'), [1, seconds === undefined ? '' : Number(seconds) / 60]);
    } else {
      const date = dateKey_(data.date);
      const value = number_(data[metric.value]);
      if (date && value !== '' && !values.has(date)) values.set(date, [value]);
    }
  }
  return values;
}

function addValues_(map, day, values) {
  if (!day || values.every(value => value === '')) return;
  const previous = map.get(day) || values.map(() => '');
  map.set(day, values.map((value, i) => value === '' ? previous[i] : Number(previous[i]) + value));
}

function mergeDaily_(old, results, start, end, today, fetchedAt) {
  const rows = new Map(old.filter(row => row[0]).map(row => [row[0], row.slice()]));
  for (let day = start; day < end; day = addDays_(day, 1)) {
    const row = rows.get(day) || [day, ...Array(HEADERS.length - 1).fill('')];
    for (const { metric, values } of results) {
      const entry = values.get(day);
      metric.columns.forEach((column, i) => { row[column] = entry?.[i] ?? ''; });
    }
    if (hasDailyData_(row) || rows.has(day)) {
      row[10] = day === today ? 'today • in progress' : 'past day';
      row[11] = fetchedAt;
      rows.set(day, row);
    }
  }
  return [...rows.values()].sort((a, b) => b[0].localeCompare(a[0]));
}

function hasDailyData_(row, includeAccountSteps = true) {
  const values = row.slice(1, 10);
  if (includeAccountSteps) values.push(row[12]);
  return values.some(value => value !== '' && value !== undefined);
}

function dateKey_(date) {
  if (!date?.year || !date?.month || !date?.day) return '';
  return [String(date.year).padStart(4, '0'), String(date.month).padStart(2, '0'),
    String(date.day).padStart(2, '0')].join('-');
}

function civilTime_(day) {
  const [year, month, date] = day.split('-').map(Number);
  return { date: { year, month, day: date }, time: { hours: 0, minutes: 0, seconds: 0 } };
}

function addDays_(day, offset) {
  const utc = new Date(day + 'T00:00:00Z');
  utc.setUTCDate(utc.getUTCDate() + offset);
  return utc.toISOString().slice(0, 10);
}

function sessionDate_(interval, side) {
  const civil = dateKey_(interval?.[side === 'start' ? 'civilStartTime' : 'civilEndTime']?.date);
  if (civil) return civil;
  const instant = Date.parse(interval?.[side + 'Time']);
  const offset = /^(-?[0-9]+(?:\.[0-9]+)?)s$/.exec(interval?.[side + 'UtcOffset'] || '')?.[1];
  return Number.isFinite(instant) && offset !== undefined
    ? new Date(instant + Number(offset) * 1000).toISOString().slice(0, 10) : '';
}

function number_(value) {
  if (value === '' || value === null || value === undefined) return '';
  const numeric = Number(value);
  return Number.isFinite(numeric) && numeric >= 0 ? numeric : '';
}
