const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'app.js'),'utf8');
function render({task,mode='storyboard',running=false,files=[],stale=false}={}){
 const p={id:'p',artifacts:{storyboard:{value:{shots:[{id:'s1',description:'Monitor screen'},{id:'s2',description:'Zhang office'}]}},storyboard_images:{approved:true,stale,value:{files}}}};
 const state={stages:{storyboard_images:{label:'分镜图'},video:{label:'视频'}},tasks:task?[{id:'t',projectId:'p',stage:'video',shotId:'s2',status:'running',createdAt:Date.now()/1000-65,agent:{name:'动画师'},...task}]:[],automations:[{id:'a',projectId:'p',mode,status:running?'running':'succeeded',index:running?0:1,taskCount:2,steps:[{stage:'storyboard_images',status:running?'running':'succeeded',completedTasks:2}]}]};
 const ctx=vm.createContext({state,p});
 vm.runInContext(source.split('\n')[0]+'\n'+source.split('\n').find(s=>s.startsWith('const labels='))+'\n'+source.split('\n').find(s=>s.startsWith('const mediaUrl='))+'\n'+source.slice(source.indexOf('function mediaTargets('),source.indexOf('function openAutomation(')),ctx);
 return {html:vm.runInContext('automationContent(p)',ctx),ctx};
}
test('ended storyboard run is explicit history and not current work',()=>{
 const {html}=render();assert.match(html,/上次自动流程 · 仅生成到分镜图 · 已结束/);assert.match(html,/当前没有正在执行的任务/);assert.match(html,/本轮新增 2 项/);assert.doesNotMatch(html,/已完成 \(2\)/);
});
test('manual video progress stays visible alongside past automation',()=>{
 const {html}=render({task:{}});assert.match(html,/镜头 2\/2 · Zhang office/);assert.match(html,/执行中 · 已用时 1分05秒/);assert.match(html,/有效素材 0\/2 段已就绪/);assert.match(html,/此任务为单独生成/);assert.match(html,/aria-label="视频进行中"><\/progress>/);
});
test('approval checkpoint gives a concrete next action',()=>{
 const {html}=render({task:{status:'awaiting_approval'}});assert.match(html,/已生成，等待审批/);assert.match(html,/审批并应用/);assert.doesNotMatch(html,/aria-label="视频进行中"/);
});
test('automation current image task includes item and valid coverage',()=>{
 const {html}=render({running:true,task:{stage:'storyboard_images',shotId:null,itemId:'s2',automationId:'a'},files:[{shotId:'s1',kind:'image'}]});assert.match(html,/本轮自动流程/);assert.match(html,/镜头 2\/2 · Zhang office/);assert.match(html,/有效素材 1\/2 张已就绪/);assert.match(html,/自动应用结果并继续下一项/);
});
test('stale images are not shown as ready',()=>{
 const {html}=render({task:{stage:'storyboard_images',itemId:'s2'},files:[{shotId:'s1'}],stale:true});assert.match(html,/有效素材 0\/2 张已就绪 · 旧素材待更新/);
});
test('character coverage counts phases and skips voice-only roles',()=>{
 const {ctx}=render();const result=vm.runInContext(`mediaCoverage({artifacts:{characters:{value:{characters:[{id:'dog',name:'Dog',states:[{id:'before',name:'Before'},{id:'after',name:'After'}]},{id:'voice',visual:false}]}},character_images:{approved:true,stale:false,value:{files:[{assetId:'dog',stateId:'before'}]}}}},'character_images')`,ctx);assert.equal(result.total,2);assert.equal(result.completed,1);
});
