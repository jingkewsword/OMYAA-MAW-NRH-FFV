// Synthetic model and event benchmark. No browser, files written or media needed.
import { editorModule } from './editor-source.mjs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { runtimeProject, projectModel } from '../../tests/helpers/runtime-project.mjs';

const baseline = 'b6133683bc14c00faa154ac9c07e251d0563c01f';

function setup(mode, n) {
  const read = path => editorModule(path, mode === 'old' ? baseline : null).replace(/^export /gm, '');
  const rows=()=>Array.from({length:n},(_,i)=>({id:'s'+i,text:'line'+i,start:i*1000,end:i*1000+999,items:[{text:'line'+i,start:i*1000,end:i*1000+999}]}));
  const pr=runtimeProject(rows(),{extensions:[{id:'en',segments:rows()}]});
  const t=pr.tracks[1]; const target={kind:'extension',track:t,trackId:t.id,index:1,segment:t.segments[1]};
  let checks=0,dirty=false,first=true,exec;
  const el={textContent:'',classList:{toggle(k,b){dirty=b},contains:()=>false}};
  const field={value:'',addEventListener(_e,fn){exec=fn}};
  const c=vm.createContext({window:{console},console,document:{getElementById:id=>id==='json-name'?el:null},
    getCurrentCuePanelTarget:()=>target,MaweBoot:{DATA:pr, SERVER_CONFIG:{}},
    MaweServerSave:{hasUnsavedProjectChanges:()=>{checks++;return c.MaweState.hasProjectChanges()}},
    MaweCueListAnchor:{cueListScroll:{},captureCueListRenderAnchor(){},restoreCueListRenderAnchor(){}},
    MaweCoreState:{},MaweViewUpdates:{invalidate(){}},getMultiSubtitleState:()=>pr,MaweDom:{cuePanelText:field,cuePanelTotalLength:{},cuePanelCharsPerSecond:{}},
    AsrEditorUtils:{...projectModel,cueMetrics:()=>({totalLength:1,charsPerSecond:1})},
    ensureCuePanelUndo(){const begin=first;first=false;return begin},getCuePanelTextElement:()=>null});
  c.MaweState=vm.runInContext(read('state/editor-state.js')+'\nMaweState = createEditorState(MaweBoot.DATA)',c);
  c.MaweState.setSnapshotReader(()=>projectModel.projectContentFields(pr));
  c.MaweState.establishProjectCheckpoint();
  vm.runInContext(read('io/editor-project-save.js')+'\ninitMaweProjectSave()',c);
  const multi=read('state/editor-multi-subtitle-core.js');
  c.MaweMultiSubtitleCore=vm.runInContext(multi.slice(multi.indexOf('  function markMultiSubtitleStateDirty()'),multi.indexOf('  function markMainSegmentsDirty('))+'\n({markMultiSubtitleStateDirty,markMultiSubtitleDirty,getExtensionSubtitleSplitMode(){}})',c);
  const wiring=read('cues/editor-wiring-cue-panel.js');
  vm.runInContext(wiring.slice(wiring.indexOf("MaweDom.cuePanelText?.addEventListener('input'"),wiring.indexOf("MaweDom.cuePanelText?.addEventListener('blur'")),c);
  function input(s){field.value=s;exec();assert.equal(target.segment.text,s)}
  function run(count) {
    first=true;checks=0;
    const start=performance.now();const cpu=process.cpuUsage();
    for(let i=0;i<count;i++){input('edited-'+i);assert.equal(dirty,true)}
    const used=process.cpuUsage(cpu),ms=performance.now()-start;
    const fullChecks=checks;
    assert(t.segments.every(c=>c._dirty));
    input('line1');assert.equal(dirty,false);
    pr.tracks[0].segments[0].vendor=1;
    input('line1');assert.equal(dirty,true);
    delete pr.tracks[0].segments[0].vendor;
    input('line1');assert.equal(dirty,false);
    c.MaweState.establishProjectCheckpoint();
    return {mode,ms:+ms.toFixed(2),cpu:(used.user+used.system)/1000,fullChecks};
  }
  return run;
}

const n = 500, count = 128;
const old = setup('old', n), updated = setup('new', n);
old(2);
updated(2);
for (const run of [old, updated, updated, old]) {
  const result = run(count);
  assert.equal(result.fullChecks, run === old ? count : 0);
  console.log(JSON.stringify({ n, count, ...result }));
}
