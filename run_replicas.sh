#!/bin/bash

# Ensure the Docker network exists
docker network create --subnet=10.10.0.0/16 asg3net || true

# Run Alice
docker run --rm -d -p 8082:8090 --net=asg3net --ip=10.10.0.2 --name=alice \
-e SOCKET_ADDRESS=10.10.0.2:8090 \
-e VIEW=10.10.0.2:8090,10.10.0.3:8090,10.10.0.4:8090 \
asg3img

# Run Bob
docker run --rm -d -p 8083:8090 --net=asg3net --ip=10.10.0.3 --name=bob \
-e SOCKET_ADDRESS=10.10.0.3:8090 \
-e VIEW=10.10.0.2:8090,10.10.0.3:8090,10.10.0.4:8090 \
asg3img

# Run Carol
docker run --rm -d -p 8084:8090 --net=asg3net --ip=10.10.0.4 --name=carol \
-e SOCKET_ADDRESS=10.10.0.4:8090 \
-e VIEW=10.10.0.2:8090,10.10.0.3:8090,10.10.0.4:8090 \
asg3img

echo "Replicas are running: Alice (8082), Bob (8083), Carol (8084)"
