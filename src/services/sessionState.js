// User-controlled downloads; no participant data is persisted to browser storage.
export const recordingSignature = (files = []) => JSON.stringify(files.map(f => [f.name, f.size, f.lastModified || 0]));
const supportKeys = ['masking', 'sleepDiary', 'startStop', 'light', 'temperature'];
const settingsKeys = ['analysisMode','participantFileMode','analysisScope','selectedFamilies','selectedMetrics','selectedAlgorithm','sharedValues','metricOverrides','algorithmParams','sleepWindowSettings','supportFileSettings','analysisWindowSettings','selectedLightMetrics','lightMetricSettings','activityChannel','previewActivityMapping','activityMapping','activitySignalSettings','activityTransform','lightTransform','csvMapping','csvSeparator','showManualMapping','exportPreferences'];
const clone = value => JSON.parse(JSON.stringify(value));
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const has = (o,k) => Object.prototype.hasOwnProperty.call(o,k);
const pick = (o, keys) => Object.fromEntries(keys.filter(k=>has(o,k)).map(k=>[k,o[k]]));
const fail = message => { throw new Error(message); };
const finitePositive = v => typeof v === 'number' && Number.isFinite(v) && v > 0;
export const PRESET_SCHEMA = 'actilab-settings-v1';
export const SESSION_SCHEMA = 'actilab-session-v2';
// Bump when analysis defaults or the protocol contract change.
export const SETTINGS_REVISION = '2026-12-10-portable-1';
export function recordingFormat(file) {
  const name = String(file?.name || '').trim().toLowerCase().replace(/\.gz$/, '');
  return name.match(/\.([a-z0-9]+)$/)?.[1] || '';
}
export function validateSettings(settings, registries = {}, { complete = false } = {}) {
  if (!object(settings)) fail('The settings JSON must contain a settings object.');
  const allowed = [...settingsKeys, 'selectedAnalysisFileNames'];
  const clean = pick(settings, allowed);
  if (complete && settingsKeys.some(k => !has(clean,k))) fail('The settings file is incomplete. Export a new configuration using this version of ActiLab.');
  const objects = ['sharedValues','metricOverrides','algorithmParams','sleepWindowSettings','supportFileSettings','analysisWindowSettings','lightMetricSettings','activitySignalSettings','csvMapping','exportPreferences'];
  for (const key of objects) if (has(clean,key) && !object(clean[key])) fail(`Invalid ${key}: expected an object.`);
  for (const key of ['selectedFamilies','selectedMetrics','selectedLightMetrics','selectedAnalysisFileNames']) if (has(clean,key) && (!Array.isArray(clean[key]) || clean[key].some(v=>typeof v!=='string'))) fail(`Invalid ${key}: expected a list of strings.`);
  const choices = { analysisMode:['standard','custom'], participantFileMode:['join','separate'], analysisScope:['metric','family'], activityMapping:['auto','original','accelerometer','mad','enmo','pim','zcm','tat'], previewActivityMapping:['auto','original','accelerometer','mad','enmo','pim','zcm','tat'] };
  for (const [key,options] of Object.entries(choices)) if (has(clean,key) && !options.includes(clean[key])) fail(`Unsupported ${key}: ${clean[key]}.`);
  for (const key of ['activityChannel','activityTransform','lightTransform','csvSeparator']) if (has(clean,key) && typeof clean[key] !== 'string') fail(`Invalid ${key}.`);
  if (has(clean,'showManualMapping') && typeof clean.showManualMapping !== 'boolean') fail('Invalid CSV mapping preference.');
  if (has(clean,'selectedAlgorithm') && clean.selectedAlgorithm !== null && typeof clean.selectedAlgorithm !== 'string') fail('Invalid sleep algorithm.');
  const {metrics, algorithms, families} = registries;
  for (const [key,registry] of [['selectedMetrics',metrics],['selectedFamilies',families]]) if (registry && clean[key]?.some(id=>!registry.includes(id))) fail(`This version does not support one or more ${key}.`);
  if (algorithms && clean.selectedAlgorithm != null && !algorithms.includes(clean.selectedAlgorithm)) fail('The saved sleep algorithm is unavailable in this version.');
  const signal = clean.activitySignalSettings || {};
  if (has(signal,'epochSeconds') && ![5,10,15,30,60].includes(Number(signal.epochSeconds))) fail('Invalid analysis epoch.');
  if (has(signal,'nonwearMethod') && !['van_hees','actipy_inspired','choi','troiano','none'].includes(signal.nonwearMethod)) fail('Invalid non-wear method.');
  if (has(signal,'rawSignal') && !object(signal.rawSignal)) fail('Invalid raw preprocessing settings.');
  if (has(signal,'countInputConfirmed') && typeof signal.countInputConfirmed !== 'boolean') fail('Invalid count-input confirmation.');
  const sleep = clean.sleepWindowSettings || {};
  if (has(sleep,'method') && !['roenneberg_aot','crespo_aot'].includes(sleep.method)) fail('Invalid sleep-window method.');
  for (const key of ['crespoParams','roennebergParams']) if (has(sleep,key) && !object(sleep[key])) fail(`Invalid ${key}.`);
  const support = clean.supportFileSettings || {};
  for (const key of ['startStop','masking','sleepDiary']) if (has(support,key) && (!object(support[key]) || (has(support[key],'manualIntervals') && !Array.isArray(support[key].manualIntervals)))) fail(`Invalid ${key} settings.`);
  const windows = clean.analysisWindowSettings || {};
  if (has(windows,'mode') && !['full','selected','both'].includes(windows.mode)) fail('Invalid analysis window mode.');
  if (has(windows,'intervalPreset') && !['manual','weekdays','weekends','specific_days'].includes(windows.intervalPreset)) fail('Invalid analysis window preset.');
  for (const key of ['manualIntervals','specificDays']) if (has(windows,key) && !Array.isArray(windows[key])) fail(`Invalid ${key}.`);
  if (has(windows,'specificDays') && windows.specificDays.some(v=>!['mon','tue','wed','thu','fri','sat','sun','monday','tuesday','wednesday','thursday','friday','saturday','sunday','0','1','2','3','4','5','6',0,1,2,3,4,5,6].includes(v))) fail('Invalid weekday selection.');
  for (const key of ['dailyStartTime','dailyStopTime']) if (has(windows,key) && (typeof windows[key] !== 'string' || (windows[key] && !/^([01]\d|2[0-3]):[0-5]\d$/.test(windows[key])))) fail(`Invalid ${key}.`);
  for (const [key, limits] of Object.entries({minimumValidHoursPerDay:[1,24],minimumValidDaysForRhythm:[1,Infinity],minimumSleepWindowCoverage:[0,1]})) {
    const value = support.masking?.[key];
    // UI may keep an empty value when custom thresholds are disabled.
    if (support.masking?.customizeDataQualityThresholds && (!Number.isFinite(Number(value)) || value==='' || value==null || Number(value)<limits[0] || Number(value)>limits[1])) fail(`Invalid ${key}.`);
  }
  for (const key of ['startStop','masking','sleepDiary']) if (has(support,key) && has(support[key],'apply') && typeof support[key].apply!=='boolean') fail(`Invalid ${key} apply setting.`);
  if (clean.exportPreferences && ['daily','aggregate'].some(k=>typeof clean.exportPreferences[k]!=='boolean')) fail('Invalid export preferences.');
  return clone(clean);
}
// Whitelist only known methodological support settings, never copy absolute timestamps
// or file identifiers. General time-of-day and weekday rules remain portable.
export function portableSettings(settings) {
  const out = pick(clone(settings), settingsKeys);
  const s = out.supportFileSettings || {};
  out.supportFileSettings = {
    startStop: {...pick(s.startStop || {}, ['apply']), manualIntervals: []},
    masking: {...pick(s.masking || {}, ['apply','respectNonwear','customizeDataQualityThresholds','validDayWindowMode','minimumValidHoursPerDay','minimumValidDaysForRhythm','minimumSleepWindowCoverage']), manualIntervals: []},
    sleepDiary: {...pick(s.sleepDiary || {}, ['apply']), manualIntervals: []},
  };
  // Fragmentation metrics can accept absolute timestamps in their free-text
  // start parameter. Keep only time-of-day or documented relative keywords.
  let omittedMetricStarts = 0;
  for (const params of Object.values(out.metricOverrides || {})) {
    if (object(params) && typeof params.start === 'string' && !/^(?:[0-2]?\d:[0-5]\d(?::[0-5]\d)?|AonT|AoffT)$/i.test(params.start.trim())) { params.start = null; omittedMetricStarts += 1; }
  }
  const w = pick(out.analysisWindowSettings || {}, ['mode','intervalPreset','specificDays','dailyStartTime','dailyStopTime']);
  const manualOnly = w.intervalPreset === 'manual' && w.mode !== 'full';
  out.analysisWindowSettings = {...w, ...(manualOnly ? {mode:'full'} : {}), manualIntervals:[]};
  return {settings:out, manualWindowOmitted:manualOnly, omittedMetricStarts};
}
// Restore target-specific attachments/intervals from current state only, never from
// a reusable protocol. An omitted manual analysis mode requires reselection.
export function mergePortableSettings(preset, current) {
  const out = portableSettings(preset).settings;
  for (const key of ['startStop','masking','sleepDiary']) out.supportFileSettings[key].manualIntervals = clone(current.supportFileSettings?.[key]?.manualIntervals || []);
  out.analysisWindowSettings.manualIntervals = clone(current.analysisWindowSettings?.manualIntervals || []);
  return out;
}
const PROFILE_KEYS = ['format','reader','representation','rate_kind','rate_hz','activity_basis','activity_unit','source_unit','columns','representation_source'];
export function profileFromQc(file, qc) {
  const p = qc?.settings_compatibility?.[0];
  if (!object(p)) fail('The backend did not return recording compatibility metadata. Update both frontend and backend.');
  const profile = {...pick(p,PROFILE_KEYS),format:recordingFormat(file)};
  return validateProfile(profile);
}
export function validateProfile(profile) {
  if (!object(profile) || !profile.format || !profile.reader || !profile.activity_basis || !['raw_xyz','epoch_activity'].includes(profile.representation) || !['native','input_epoch'].includes(profile.rate_kind) || !finitePositive(profile.rate_hz)) fail('Recording sampling frequency or data representation could not be verified. Check the file and CSV mapping in Initial QC.');
  if ((profile.representation==='raw_xyz') !== (profile.rate_kind==='native')) fail('Invalid recording frequency type.');
  const p = pick(profile,PROFILE_KEYS);
  for (const key of ['format','reader','representation','rate_kind','activity_basis']) if (typeof p[key]!=='string') fail('Invalid recording compatibility metadata.');
  for (const key of ['activity_unit','source_unit','representation_source']) if (p[key]!=null && typeof p[key]!=='string') fail('Invalid recording units.');
  if (p.columns!=null && (!object(p.columns) || Object.values(p.columns).some(v=>v!=null&&typeof v!=='string'))) fail('Invalid tabular column compatibility metadata.');
  return {...p, activity_unit:p.activity_unit ?? null, source_unit:p.source_unit ?? null, representation_source:p.representation_source ?? null, columns:Object.fromEntries(Object.entries(p.columns || {}).sort(([a],[b])=>a.localeCompare(b)))};
}
export function compareProfiles(saved, target) {
  const a=validateProfile(saved), b=validateProfile(target);
  const differences=[];
  for (const [key,label] of [['format','file format'],['reader','detected reader'],['representation','input representation'],['rate_kind','frequency type'],['activity_basis','resolved activity measure'],['activity_unit','activity units'],['source_unit','input acceleration units'],['representation_source','processing source']]) if(a[key]!==b[key]) differences.push(label);
  // Device/CSV rates may be rounded by the decoder. 0.1% relative tolerance.
  if (Math.abs(a.rate_hz-b.rate_hz)>Math.max(a.rate_hz,b.rate_hz)*0.001) differences.push(`sampling frequency (${a.rate_hz} vs ${b.rate_hz} Hz)`);
  if (JSON.stringify(a.columns)!==JSON.stringify(b.columns)) differences.push('tabular column mapping');
  return differences;
}
export function requireCompatible(saved, targets) {
  if (!targets.length) fail('Upload at least one recording first.');
  targets.forEach((profile,index)=>{const differences=compareProfiles(saved,profile);if(differences.length) fail(`Recording ${index+1} is incompatible: ${differences.join(', ')}. No settings were applied.`);});
}
export function makePreset(settings, profiles, registries) {
  if (!profiles.length) fail('Upload and inspect at least one recording before saving settings.');
  requireCompatible(profiles[0], profiles);
  const {settings:clean,manualWindowOmitted,omittedMetricStarts}=portableSettings(validateSettings(settings,registries,{complete:true}));
  return {schema:PRESET_SCHEMA,revision:SETTINGS_REVISION,createdAt:new Date().toISOString(),compatibility:validateProfile(profiles[0]),settings:clean,manualWindowOmitted,omittedMetricStarts};
}
export function readPreset(preset, registries) {
  if (preset?.schema!==PRESET_SCHEMA || preset.revision!==SETTINGS_REVISION) fail('Unsupported analysis settings version. Export a new settings file or use a matching ActiLab version.');
  const clean=validateSettings(preset.settings,registries,{complete:true});
  return {settings:portableSettings(clean).settings, compatibility:validateProfile(preset.compatibility), manualWindowOmitted: preset.manualWindowOmitted===true, omittedMetricStarts:Number(preset.omittedMetricStarts)||0};
}
const encode = file => new Promise((resolve,reject) => {const reader=new FileReader();reader.onload=()=>resolve({name:file.name,type:file.type,lastModified:file.lastModified,data:reader.result});reader.onerror=reject;reader.readAsDataURL(file);});
export async function makeSession(files, settings, registries) {
  const attachments={};
  for (const key of supportKeys) attachments[key]=await Promise.all((files[key]||[]).map(encode));
  return {schema:SESSION_SCHEMA, revision:SETTINGS_REVISION, createdAt:new Date().toISOString(), recordingSignature:recordingSignature(files.actigraphy),settings:validateSettings(settings,registries,{complete:true}),attachments};
}
export async function restoreSession(session, recordings, registries) {
  const legacy = session?.schema==='actilab-session-v1';
  if ((!legacy && (session?.schema!==SESSION_SCHEMA || session.revision!==SETTINGS_REVISION)) || !recordings.length || session.recordingSignature!==recordingSignature(recordings)) fail('Select the original recording(s), in the original order, before importing the matching full session.');
  const settings = validateSettings(session.settings,registries,{complete:!legacy});
  if (!object(session.attachments) || supportKeys.some(key=>!Array.isArray(session.attachments[key]))) fail('The full session is missing support-file attachment lists.');
  const files={};
  for (const key of supportKeys) files[key]=await Promise.all(session.attachments[key].map(async f=>{
    if (!object(f) || typeof f.name!=='string' || typeof f.data!=='string' || !/^data:[^,]*;base64,/i.test(f.data)) fail('Invalid session attachment.');
    const response=await fetch(f.data);if(!response.ok) fail('Could not decode session attachment.');
    const blob=await response.blob();return new File([blob],f.name,{type:f.type,lastModified:f.lastModified});
  }));
  return {settings,files};
}
