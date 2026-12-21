/** Same bridge profile; official SDK and a stable message UUID prevent retry duplicates. */
import {readFile,writeFile,rename} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {createHash} from 'node:crypto';
import sdk from '/mnt/SDD128G/lark-codex-bridge/node_modules/@larksuiteoapi/node-sdk/lib/index.js';
const [reportPath,receiptPath,chat,runId]=process.argv.slice(2);
try {
 if(process.env.LARK_CHANNEL!=='1'||!process.env.LARK_CHANNEL_PROFILE||!process.env.LARK_CHANNEL_HOME)throw Error('bridge_context_required');
 if(!reportPath||!receiptPath||!chat||!runId)throw Error('missing_arguments');
 const root=JSON.parse(await readFile(join(process.env.LARK_CHANNEL_HOME,'config.json'),'utf8'));
 const profile=root.profiles?.[process.env.LARK_CHANNEL_PROFILE];const app=profile?.accounts?.app;
 if(!app?.id||app.secret?.source!=='file')throw Error('unsupported_current_profile_credential');
 const pn=app.secret.provider??profile.secrets?.defaults?.file??'default';const provider=profile.secrets?.providers?.[pn];
 const secretPath=provider?.path?join(provider.path,app.secret.id):app.secret.id;
 const appSecret=(await readFile(secretPath,'utf8')).trim();
 const client=new sdk.Client({appId:app.id,appSecret,loggerLevel:sdk.LoggerLevel.fatal});
 const text=await readFile(reportPath,'utf8');if(text.length>12000)throw Error('report_too_long');
 const uuid=createHash('sha256').update(chat+'|'+runId).digest('hex').slice(0,32);
 const result=await client.im.v1.message.create({params:{receive_id_type:'chat_id'},data:{receive_id:chat,msg_type:'text',content:JSON.stringify({text}),uuid}});
 if(result.code!==0||!result.data?.message_id)throw Error('lark_send_failed_'+result.code);
 const receipt={run_id:runId,message_id:result.data.message_id,uuid,sent_at:new Date().toISOString()};
 await writeFile(receiptPath+'.tmp',JSON.stringify(receipt,null,2),{mode:0o600});await rename(receiptPath+'.tmp',receiptPath);
 console.log(JSON.stringify({status:'sent',message_id:receipt.message_id}));
} catch(e){console.error(JSON.stringify({status:'failed_or_unknown',reason:String(e.message||e.name).replace(/https?:\/\/\S+/g,'[url]').slice(0,160)}));process.exitCode=1;}
