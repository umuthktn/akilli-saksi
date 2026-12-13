#!/bin/sh
# Native (PC) build of the firmware core for the SIL test bench.
set -e
cd "$(dirname "$0")"
g++ -std=c++11 -O2 -Wall -Wextra -fPIC -shared -I../src/core -I../src/app \
    ../src/core/controller.cpp ../src/app/device_app.cpp c_api.cpp app_api.cpp -o libsaksi.so
echo "built $(pwd)/libsaksi.so"
