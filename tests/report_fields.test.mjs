import test from 'node:test';
import assert from 'node:assert/strict';
import { extractedFields, fieldPresentation, hasDisplayValue, fieldDisplayable } from '../static/js/report-fields.js';

test('presentation preserves original numeric precision, abnormal intervals, and literal internal whitespace',()=>{
 for(const raw_value of ['32.0','17.0','0.0','100.25～100.50','204.25~103.50','107 50-107.75']){
   const value_type=raw_value.includes('～')||raw_value.includes('~')||raw_value.includes('-')?'range':'number';
   const source={label:'原指标',value_type,raw_value,value:0,unit:'m'};
   assert.equal(fieldPresentation(source).value,raw_value);
   assert.equal(source.raw_value,raw_value);
 }
 assert.equal(String(fieldPresentation({label:'数值',value_type:'number',raw_value:0,value:0}).value),'0');
 assert.equal(String(fieldPresentation({label:'系统计算',method:'system_calculation',raw_value:'输入式 2+0.5',value:2.5,value_type:'number',unit:'m'}).value),'2.5');
});

test('unit is separate from heading and value while descriptive parentheses and dimensionless meaning survive',()=>{
 const percentage=fieldPresentation({label:'规范名',raw_name:'镜煤含量（约）（%）',raw_value:'32.0 %',value:32,value_type:'number',unit:'%'});
 assert.equal(percentage.label,'镜煤含量（约）');assert.equal(percentage.value,'32.0');assert.equal(percentage.unit,'%');
 const depth=fieldPresentation({label:'深度',raw_name:'取样深度(m)',raw_value:'100.25～100.50 m',value_type:'range',unit:'m'});
 assert.equal(depth.label,'取样深度');assert.equal(depth.value,'100.25～100.50');assert.equal(depth.unit,'m');
 const evidenceName=fieldPresentation({label:'深度',raw_name:'深度',display_name:'样品深度',display_name_source:'source_heading',raw_value:'2.00',value_type:'number',unit:'m'});
 assert.equal(evidenceName.label,'样品深度');
 assert.equal(fieldPresentation({label:'鉴定名称',value_type:'text',raw_value:'模拟岩样甲',unit:''}).unit,'—');
 assert.equal(fieldPresentation({label:'单位缺失数值',value_type:'number',raw_value:'0.00',unit:''}).unit,'—');
 assert.equal(fieldPresentation({label:'无量纲量',value_type:'number',raw_value:'0.00',unit:'',dimensionless:true}).unit,'无量纲');
 assert.equal(fieldPresentation({label:'原文明示无量纲',value_type:'number',raw_value:'0.00',unit:'无量纲'}).unit,'无量纲');
});

test('unconfirmed units display only their literal original heading without changing eligibility or values',()=>{
 const range={raw_name:'次裂隙长度(/cm)',raw_value:'0.25~2.50',value:{min:0.25,max:2.50},value_type:'range',unit:'',numeric_eligible:false,numeric_quality:{status:'unit_unresolved'}};
 const before=structuredClone(range);
 assert.equal(fieldPresentation(range).unit,'/cm');
 assert.deepEqual(range,before);
 const width={...range,raw_name:'主裂隙宽度(μm)（原文下行未注明含义）',raw_value:'36',value:36,value_type:'number',review_required:true};
 assert.equal(fieldPresentation(width).unit,'μm');
 assert.equal(fieldPresentation(width).label,'主裂隙宽度');
 assert.equal(fieldPresentation({...width,raw_name:'主裂隙长度(cm)（原文下行未注明含义）',raw_value:'/0.25',value:'/0.25',value_type:'text',numeric_quality:undefined}).unit,'cm');
 assert.equal(fieldPresentation({...range,raw_name:'长度(约)'}).unit,'—');
 assert.equal(fieldPresentation({...range,raw_name:'长度(cm)',numeric_quality:undefined}).unit,'—');
 assert.equal(fieldPresentation({...range,unit:'mm'}).unit,'mm');
 assert.equal(fieldPresentation({...range,dimensionless:true}).unit,'无量纲');
 assert.equal(fieldPresentation(width).value,'36');
 assert.equal(width.unit,'');assert.equal(width.numeric_eligible,false);
});

test('absent field placeholders are omitted while zero and literal observations survive without changing eligibility',()=>{
 for(const value of [null,undefined,'','  ','—','-','/','原文未提供','未提供','未注明','N/A',[],{},[null,'—',{}],{min:null,max:null},{nested:{values:[null,'']}}]){
  assert.equal(hasDisplayValue(value),false,String(value));
  assert.equal(fieldDisplayable({raw_value:value,value}),false,String(value));
 }
 for(const value of [0,false,'0.00','/0.25','未检出','无裂隙',[null,0],{min:0,max:null},{min:null,max:2},{nested:{values:[false]}}]){
  const source={raw_value:value,value,numeric_eligible:false,review_required:true};
  const before=structuredClone(source);
  assert.equal(fieldDisplayable(source),true,String(value));
  assert.deepEqual(source,before);
 }
});

test('each numeric source keeps its exact spelling, unit and independent measurement', () => {
  const original = { key: 'd', raw_name: '真密度(g/cm3)', raw_value: '1.70', value_type: 'number', unit: 'g/cm³' };
  const fields = [{ ...original, source_id: 'a' }, { ...original, source_id: 'b' }];
  const result = extractedFields({ fields });
  assert.deepEqual(result.map(x => x.source_id), ['a', 'b']);
  assert.deepEqual(result.map(x => fieldPresentation(x).value), ['1.70', '1.70']);
  assert.deepEqual(result[0].members, [fields[0]]);
  assert.equal(fields[0].methods, undefined);
});
