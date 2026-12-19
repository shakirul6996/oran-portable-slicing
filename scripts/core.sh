set -eu
cd /open5gs
export UE_GATEWAY_IP=10.45.1.1 UE_IP_RANGE=10.45.1.0/24 INSTALL_ARCH=x86_64-linux-gnu
envsubst <open5gs-5gc.yml.in >open5gs-5gc.yml
mongod --bind_ip 127.0.0.1 --logpath /tmp/mongo.log --fork
python3 setup_tun.py --ip_range "$UE_IP_RANGE" --enable-forwarding
python3 add_users.py --mongodb 127.0.0.1 --subscriber_data /open5gs/subscriber_db.csv
exec stdbuf -o L 5gc -c open5gs-5gc.yml
