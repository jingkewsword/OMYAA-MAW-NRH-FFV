// Synthetic model and event benchmark. No browser, files written or media needed.
import { editorModule } from './editor-source.mjs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { runtimeProject, projectModel } from '../../tests/helpers/runtime-project.mjs';
import { createUtilsModule as createHistory } from '../../web/shared/utils/history.js';
import { createUtilsModule as createData } from '../../web/shared/utils/data.js';

const baseline = '9238e4a5d384429d69b3ef9ce61e965c7c300e7f';
const historyUtils = createHistory(createData({}));

function make(old,role,n){
 const rows=prefix=>Array.from({length:n},(_,i)=>({id:'s'+i,text:prefix+i,items:Array.from({length:4},(_,j)=>({text:'字'+j,start:i*1000+j*100,end:i*1000+j*100+99,start_frame:j*3,end_frame:j*3+3})),vendor:{i}}));
 const pr=runtimeProject(rows('主'),role==='main'?{}:{extensions:[{id:'en',segments:rows('副')}],overlay:{segments:rows('叠')}});
 const index=n-1,track=pr.tracks.find(t=>t.role===role);
 const cue=()=>track.segments[index],hint={trackId:track.id,index};
 let reads=0,parses=0,dirty;
 const el={textContent:'',classList:{toggle(_,b){dirty=b},contains:()=>false}};
 const c=vm.createContext({window:{console},console,document:{getElementById:id=>id==='json-name'?el:null},
 JSON:{stringify:JSON.stringify,parse(s){if(s.length>1000)parses++;return JSON.parse(s)}},
 MaweBoot:{DATA:pr,SERVER_CONFIG:{}},MaweServerSave:{hasUnsavedProjectChanges:()=>c.MaweState.hasProjectChanges()},
 MaweInlineEdit:{},MaweWordTiming:{clearSelection(){}},MaweCoreState:{},MaweDom:{searchEl:{value:''},selCountEl:{}},
 MaweCuePanelState:{currentCuePanelKind:role==='secondary'?'extension':role,currentCuePanelIdx:index,currentCuePanelTrackId:track.id,resetCuePanelEditState(){}},
 MaweCueListAnchor:{captureCueListRenderAnchor(){}}, MaweSelection:{clearSelection(){},selectedIdxs:new Set(),selectedExtensionIdxs:new Set(),updateMultiSelectionClasses(){}},
 MaweMultiSubtitleCore:{getExtensionTrack:()=>track,multiSubtitleWaveformStructureKey(){},normalizeMultiSubtitleState(){}},
 getOverlayTrack:()=>track,MawePlaybackLoop:{},MaweViewUpdates:{invalidate(){}},MaweAssCuePosition:null,MaweAssManagerWiring:null,MaweAssFrame:null,
 MaweHint:{flashHint(){}},renderAll(){},renderCurrentCuePanel(){},AsrEditorUtils:{...projectModel,...historyUtils}});

 function init(path, fn) {
   const source = editorModule(path, old ? baseline : null)
     .replace(/^export let Mawe/gm, 'var Mawe')
     .replace(/^export /gm, '');
   vm.runInContext(source + '\n' + fn + '()', c);
 }
 init('state/editor-state.js','initMaweState'); const s=c.MaweState;
 s.setSnapshotReader(()=>{reads++;return pr});s.establishProjectCheckpoint();
 init('io/editor-project-save.js','initMaweProjectSave');init('state/editor-history.js','initMaweHistory');
 const h=c.MaweHistory;
 const start=s.projectCheckpoint();
 h.commitRecord(role==='main'?h.panelRecord('edit',index):h.captureSegmentsRecord('edit'));
 cue().text=cue().items[0].text='已保存的修改';
 const sent=s.projectCheckpoint();
 assert(s.savedCueTextDiffers(hint));
 function save(){if(old)s.noteSavedSegments(s.projectCheckpoint());else s.prepareSavedSegments()();s.markSaved()}
 save();
 return async function pass(){
   const idle=()=>new Promise(resolve=>setTimeout(resolve,62));
   await idle(); reads=parses=0; let a=performance.now();
   h.performUndo();const undo=performance.now()-a,ur=reads;
   assert.equal(dirty,true);assert.equal(s.changes.projectImportDirty,true);assert.equal(s.projectCheckpoint(),start);
   await idle();reads=0;a=performance.now();
   h.performRedo();const redo=performance.now()-a,rr=reads;
   assert.equal(dirty,false);assert.equal(s.changes.projectImportDirty,false);assert.equal(s.projectCheckpoint(),sent);
   await idle();s.savedCueTextDiffers(hint);parses=0;
   cue().text='短暂停顿后的修改';
   a=performance.now();save();const ms=performance.now()-a;
   cue().text='又输入了一个字';a=performance.now();assert(s.savedCueTextDiffers(hint));const first=performance.now()-a;
   const rebuilt=parses;
   cue().text='已保存的修改';save();assert.equal(s.hasProjectChanges(),false);assert.equal(s.projectCheckpoint(),sent);

   assert.equal(ur, old ? 3 : 0);
   assert.equal(rr, old ? 2 : 1);
   assert.equal(rebuilt, old ? 1 : 0);
   return {undoChecks: ur, redoChecks: rr, largeParses: rebuilt, undo, redo,
     checkpoint: ms, firstLookup: first, combined: ms + first};
 };
}

for (const [role, n, repetitions] of [['main', 1000, 6], ['secondary', 20, 1], ['overlay', 20, 1]]) {
  const pair = [make(true, role, n), make(false, role, n)];
  const samples = [[], []];
  for (let i = 0; i < repetitions; i++) {
    for (const j of i % 2 ? [1, 0] : [0, 1]) {
      const result = await pair[j]();
      if (i || repetitions === 1) samples[j].push(result);
    }
  }
  for (const [j, rows] of samples.entries()) {
    const median = key => rows.map(r => r[key]).sort((a,b) => a-b)[Math.floor(rows.length/2)];
    const summary = Object.fromEntries(Object.keys(rows[0]).map(k => [k, +median(k).toFixed(4)]));
    console.log(JSON.stringify({role, n, mode: j ? 'new' : 'old', ...summary, count: rows.length}));
  }
}
