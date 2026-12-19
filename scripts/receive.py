import socket,selectors,time
sel=selectors.DefaultSelector()
for p in (5000,6000):
 s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
 # The old fixed host address is not assigned in the portable Open5GS namespace.
 s.bind(('0.0.0.0',p))
 sel.register(s,selectors.EVENT_READ,p)
while True:
 for k,_ in sel.select():
  data,addr=k.fileobj.recvfrom(2048)
  print(time.time(),addr[0],k.data,len(data),flush=True)
