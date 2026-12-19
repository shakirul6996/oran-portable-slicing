"""Candidate-only control adapter. No Docker API socket in this container."""
import socket,json,types
errors=types.SimpleNamespace(NotFound=LookupError)
def rpc(name,method,arg=None):
 with socket.socket(socket.AF_UNIX) as s:
  s.settimeout(55)
  s.connect('/island/control')
  s.sendall(json.dumps([name,method,arg]).encode()+b'\n')
  r=json.loads(s.makefile('rb').readline())
  if 'error' in r: raise RuntimeError(r['error'])
  return r['result']
class Container:
 def __init__(self,name):
  self.name=name
  self.reload()
 def reload(self):
  self.attrs=rpc(self.name,'inspect')
  self.status=self.attrs['State']['Status']
  self.id=self.attrs['Id']
 def start(self):rpc(self.name,'start')
 def stop(self,timeout=3):rpc(self.name,'stop')
 def logs(self,since=None,**kw):return rpc(self.name,'logs',since).encode()
 def exec_run(self,cmd,environment=None,**kw):
  code,output=rpc(self.name,'exec',[cmd,environment])
  return types.SimpleNamespace(exit_code=code,output=output.encode())
class Client:
 def __init__(self):self.containers=self
 def get(self,name):return Container(name)
 def list(self,**kw):return [Container("traffic")]
 def close(self):pass
def from_env(**kw):return Client()
