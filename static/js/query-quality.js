import {api,el,button,notice,loading,empty,openPanel,display,showSource,table} from './common.js';

export function showProblems(payload) {
  const scope=JSON.parse(JSON.stringify(payload));let page=1;
  async function show() {
    const {body}=openPanel('待核对值');body.append(loading('正在读取对应范围的问题值…'));
    try{
      const data=await api.post('/api/query/problems',{...scope,page,page_size:10});if(!body.isConnected)return;
      body.replaceChildren(notice('问题值范围',`${data.scope_label}；${scope.report_type || '全部报告类型'}。共 ${data.total} 条问题值；一值多原因合并展示，不代表这些值满足查询条件。`,'info'));
      for(const item of data.items){
        body.append(el('article',{class:'quality-value-item',dataset:{problemId:item.id}},
          el('strong',{},item.label),el('p',{class:'hint'},item.file_name),
          button(`样品/实验：${item.sample_no || item.testing_no || '未能确认样品标识'}`,()=>recordPanel(item,show),'text-button'),
          el('p',{class:'hint'},`${item.record_type || '实验上下文未明确'}${item.detail_id ? ` · 明细 ${item.detail_label || item.detail_local_id || item.detail_id}（${item.detail_association==='confirmed' ? '关联已保存' : '未能确认归属'}）` : ' · 检测记录主字段'}${item.context ? ' · '+item.context.split('|').join(' / ') : ''}`),
          el('p',{},`原文值：${item.raw_value ?? '未保存原文值'}；原始单位：${item.raw_unit || '未注明'}`),
          el('p',{},`规范数值：${item.normalized_status}（不将原文当成缺失）`),
          el('p',{class:'quality-reasons'},`受限原因：${[...new Set([...item.reason_labels,...item.reasons])].join('；')}`),
          item.source_state==='available' ? button('查看原文',()=>showSource(item.report_id,item.source_id,{onBack:show}),'text-button') : el('p',{class:'hint'},'来源未保存或已缺失，不能打开原文定位'),
          item.original_available ? null : el('p',{class:'hint'},'原文件当前不可用；有来源时仍可查看已保存片段。')));
      }
      if(!data.items.length)body.append(empty('该范围没有受限值','数据按打开时的同一范围重新读取。'));
      body.append(el('div',{class:'toolbar-group'},button('上一页问题值',()=>{page--;show()},'secondary-button',{disabled:page<=1}),
        el('span',{class:'hint'},`问题值第 ${page} / ${Math.max(1,Math.ceil(data.total/10))} 页`),
        button('下一页问题值',()=>{page++;show()},'secondary-button',{disabled:page*10>=data.total})));
    }catch(error){if(body.isConnected)body.replaceChildren(notice('问题值读取失败',error.message,'error'))}
  }
  show();
}

async function recordPanel(item,onBack){
  const {body}=openPanel('样品与实验核对');body.append(loading('正在读取该检测记录…'));
  try{
    const record=await api.get('/api/records/'+encodeURIComponent(item.record_id));if(!body.isConnected)return;
    const source=id=>id ? button('查看原文',()=>showSource(item.report_id,id,{onBack:()=>recordPanel(item,onBack)}),'text-button') : el('span',{class:'hint'},'来源未保存');
    body.replaceChildren(button('← 返回问题值列表',onBack,'text-button'),el('h3',{},record.sample_no || record.testing_no || '未能确认样品标识'),
      el('p',{},[record.file_name,record.well,record.stratum,record.record_type].filter(Boolean).join(' · ')),
      notice('当前核对值',`${item.label}：原文 ${item.raw_value ?? '未保存'}；没有可靠规范数值。${item.reasons.join('；')}`,'warning'),source(item.source_id));
    let fields=record.fields || [];
    if(item.detail_id){
      const detail=item.detail_association==='confirmed' && (record.details || []).find(d=>String(d.id)===String(item.detail_local_id));
      body.append(el('h3',{},detail?.label || item.detail_label || '实验明细'));
      if(detail)fields=detail.fields || [];
      else {fields=[];body.append(notice('未能确认明细载荷归属','不会展示同报告的其他实验行替代。','warning'))}
    }
    body.append(el('p',{class:'hint'},'下表供原文核对；已保存提取值不表示取得了可靠规范数值资格。'),
      table(['原字段','原文值','已保存取值','值的来源','原文来源'],fields.map(f=>[f.label || f.raw_name,display(f.raw_value),display(f.value),f.method==='system_calculation'?'系统计算':'程序提取',source(f.source_id)])));
  }catch(error){if(body.isConnected)body.replaceChildren(button('← 返回问题值列表',onBack,'text-button'),notice('记录读取失败',error.message,'error'))}
}

export function qualityNotice(summary,label,payload){
  const reasons=Object.values(summary.reasons || {}).map(r=>r.label).join('、');
  return el('div',{class:'query-quality-notice'},notice(label,`${summary.restricted_values} 条受限字段值，涉及 ${summary.record_count} 条检测记录、${summary.report_count} 份报告${reasons ? '；主要原因：'+reasons : ''}。原因可能重叠，计数不相加。`,'info'),
    summary.restricted_values ? button('查看待核对值',()=>showProblems(payload),'text-button') : null);
}
