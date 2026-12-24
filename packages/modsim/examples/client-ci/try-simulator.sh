set -e
. .venv/bin/activate

export MODSIM_CONTROL_TOKEN=choose-a-long-random-token
auth="Authorization: Bearer $MODSIM_CONTROL_TOKEN"
control=http://127.0.0.1:${CONTROL_PORT:-8080}

# Start the simulator in the background and stop it when this script ends.
modsim --config device.tm.json --data device.data.json \
  --port "${MODBUS_PORT:-5020}" --control "${CONTROL_PORT:-8080}" &
simulator=$!
trap 'kill $simulator' EXIT
until curl -fs -H "$auth" "$control/devices"; do
  kill -0 $simulator
  sleep 0.1
done

# Change a value, then make the next request fail with exception code 6.
curl -fsS -H "$auth" -X PATCH -d '{"voltage": 253}' "$control/devices/1/points"
curl -fsS -H "$auth" -X PUT -d '{"faults": [{"kind": "exception", "code": 6, "count": 1}]}' \
  "$control/devices/1/faults"
curl -fsS -H "$auth" "$control/devices/1/points"
