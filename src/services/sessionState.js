// Session files are user-controlled downloads; no participant data goes into browser storage.
export const recordingSignature = (files=[]) => JSON.stringify(files.map(f => [f.name, f.size, f.lastModified || 0]));
const supportKeys = ['masking','sleepDiary','startStop','light','temperature'];
const encode = file => new Promise((resolve,reject) => {const reader=new FileReader();reader.onload=()=>resolve({name:file.name,type:file.type,lastModified:file.lastModified,data:reader.result});reader.onerror=reject;reader.readAsDataURL(file);});
export async function makeSession(files, settings) {
  const attachments={};
  for(const key of supportKeys) attachments[key]=await Promise.all((files[key]||[]).map(encode));
  return {schema:'actilab-session-v1', recordingSignature:recordingSignature(files.actigraphy), settings, attachments};
}
export async function restoreSession(session, recordings) {
  if(session?.schema!=='actilab-session-v1'||!session.settings||session.recordingSignature!==recordingSignature(recordings)) throw new Error('Select the original recording(s), in the original order, before importing the matching session.');
  const files={};
  for(const key of supportKeys) files[key]=await Promise.all((session.attachments?.[key]||[]).map(async f=>{
    if(typeof f.data!=='string'||!f.data.startsWith('data:')) throw new Error('Invalid session attachment.');
    const blob=await (await fetch(f.data)).blob();return new File([blob],f.name,{type:f.type,lastModified:f.lastModified});
  }));
  return {settings:session.settings,files};
}
