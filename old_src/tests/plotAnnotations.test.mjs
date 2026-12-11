import test from 'node:test';
import assert from 'node:assert/strict';
import {annotationBands, annotationTracks, bandsAt, visibleBands, intervalDetails, timestampMs} from '../services/plotAnnotations.js';
const base='2026-12-10T';
const row=(a,b,more={})=>({start:base+a+'Z',stop:base+b+'Z',...more});
test('adjacent detector windows merge without merging across gaps or methods',()=>{
 const bands=annotationBands({nonwear:[row('00:00','00:15',{method:'van_hees',excluded:false}),row('00:15','00:30',{method:'van_hees',excluded:false}),row('00:45','01:00',{method:'van_hees',excluded:false}),row('01:00','01:15',{method:'choi',excluded:false})]});
 assert.equal(bands.length,3); assert.equal(bands[0].stop,base+'00:30Z'); assert.match(intervalDetails(bands[0]).join(' '),/exclusion off/);
});
test('short annotation between sampled points is retained and clipped exactly',()=>{
 const bands=annotationBands({masking:[row('00:01','00:02')]});
 const visible=visibleBands(bands,timestampMs(base+'00:00Z'),timestampMs(base+'00:10Z'));
 assert.equal(visible.length,1); assert.equal(visible[0].x2-visible[0].x1,60000);
 const clipped=visibleBands(bands,timestampMs(base+'00:01:30Z'),timestampMs(base+'00:10Z'));
 assert.equal(clipped[0].x2-clipped[0].x1,30000); assert.equal(clipped[0].start,bands[0].start);
});
test('overlapping states and same-state overlaps all get separate tracks',()=>{
 const bands=annotationBands({sleepDiary:[row('00:00','02:00',{state:'NIGHT'}),row('01:00','03:00',{state:'NIGHT'}),row('01:00','01:30',{state:'NAP'})],nonwear:[row('01:00','01:15')]});
 const tracks=annotationTracks(visibleBands(bands,timestampMs(base+'00:00Z'),timestampMs(base+'04:00Z')));
 assert.equal(tracks.length,3); assert.equal(tracks.find(t=>t.label==='Diary: NIGHT').rows.length,2);
 assert.equal(bandsAt(bands,timestampMs(base+'01:10Z')).length,4);
 assert.equal(bandsAt(bands,timestampMs(base+'01:15Z')).length,3);
});
test('invalid intervals skipped and timestamps with explicit offset compared correctly',()=>{
 assert.equal(annotationBands({masking:[{start:'bad',stop:'bad'},row('01:00','00:00')]}).length,0);
 assert.equal(timestampMs('2026-12-10 01:00:00-04:00'),timestampMs('2026-12-10T05:00:00Z'));
});
