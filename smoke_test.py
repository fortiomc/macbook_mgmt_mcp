import json, sys
from urllib.request import Request, urlopen
URL='http://127.0.0.1:8765/mcp'
def call(method, params, id):
    req=Request(URL,data=json.dumps(dict(jsonrpc='2.0',id=id,method=method,params=params)).encode(),headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-03-26'})
    with urlopen(req,timeout=5) as r: data=json.load(r)
    if 'error' in data: raise RuntimeError(data['error'])
    return data['result']
def main():
    info=call('initialize',dict(protocolVersion='2025-03-26',capabilities={},clientInfo=dict(name='devmcp-test',version='0.3.0')),1)
    tools=call('tools/list',{},2)
    expected={'list_devices','ssh_read','ssh_exec','serial_list','serial_open','serial_read','serial_write','session_close','ssh_session_open','ssh_session_read','ssh_session_write','ssh_session_close','file_download','file_upload','workspace_list','workspace_run','workspace_artifacts','workspace_bench','workspace_bench_run','workspace_job','workspace_disk_usage'}
    actual={t['name'] for t in tools['tools']}
    if not expected<=actual: raise RuntimeError('Missing tools: '+str(expected-actual))
    result=call('tools/call',dict(name='list_devices',arguments={}),3)
    if result.get('isError'): raise RuntimeError(result)
    workspace=call('tools/call',dict(name='workspace_list',arguments={}),4)
    if workspace.get('isError'): raise RuntimeError(workspace)
    print('PASS: initialize, tools/list, list_devices, workspace_list')
if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(f'FAIL: MCP smoke test: {exc}', file=sys.stderr)
        sys.exit(1)
