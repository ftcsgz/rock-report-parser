import {test} from 'node:test';import assert from 'node:assert/strict';
import {matchFields,reconcileConditions,contextText} from '../static/js/field-catalog.js';
const fields=[{key:'a',label:'密度',aliases:['Density'],unit:'g/cm³',report_types:['气体实验'],context:'气体|条件A',catalog_status:'regular',supported_ops:['eq','gt']},{key:'b',label:'密度',aliases:['旧密度'],unit:'MPa',context:'地应力|条件B',catalog_status:'candidate'}];
test('别名、单位、上下文可搜索，同名字段有不同上下文',()=>{
 assert.deepEqual(matchFields(fields,'density',false).map(f=>f.key),['a']);assert.equal(matchFields(fields,'MPa',false).length,0);
 assert.equal(matchFields(fields,'旧 密 度',true)[0].key,'b');assert.equal(matchFields(fields,'条件B',true)[0].key,'b');assert.notEqual(contextText(fields[0]),contextText(fields[1]));
});
test('类型变更保留有效条件和值，明确返回被移除项',()=>{
 const a={field:'a',op:'gt',value:'1.4'},b={field:'b',op:'eq',value:'x'};
 assert.deepEqual(reconcileConditions([a,b],[fields[0]]),{kept:[a],removed:[b]});
});
