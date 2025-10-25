from flask import Flask, request, jsonify
from collections import defaultdict
import threading
import requests
import time

app = Flask(__name__)

# In-memory structures
view = set()
kvs_store = {}
causal_metadata = {}  # key -> vector clock
self_address = None
replica_state = defaultdict(lambda: "healthy")

# Constants
HEALTH_CHECK_INTERVAL = 5  # seconds
HEALTH_CHECK_TIMEOUT = 5  # seconds
RETRY_INTERVAL = 1  # seconds
MAX_RETRIES = 3  # Maximum number of retries for broadcast
ANTI_ENTROPY_INTERVAL = 2  # seconds

# Initialize self_address and view from environment variables
import os
self_address = os.environ.get('SOCKET_ADDRESS')
view_string = os.environ.get('VIEW')
if view_string:
    view = set(view_string.split(','))

# Health Check Thread
def health_check():
    """
    Periodically checks the health of other replicas and updates the view.
    """
    while True:
        for replica in list(view):
            if replica != self_address:
                try:
                    response = requests.get(f"http://{replica}/health", timeout=HEALTH_CHECK_TIMEOUT)
                    if response.status_code == 200:
                        replica_state[replica] = "healthy"
                except Exception:
                    # Mark replica as unreachable
                    if replica_state[replica] == "healthy":
                        print(f"Replica {replica} is unreachable. Confirming...")
                        time.sleep(HEALTH_CHECK_INTERVAL)  # Wait and confirm
                        try:
                            response = requests.get(f"http://{replica}/health", timeout=HEALTH_CHECK_TIMEOUT)
                            if response.status_code == 200:
                                replica_state[replica] = "healthy"
                                continue
                        except Exception:
                            print(f"Confirmed {replica} is down. Removing from view.")
                            replica_state[replica] = "unreachable"
                            view.remove(replica)
                            broadcast_view_update(replica, "DELETE")
        time.sleep(HEALTH_CHECK_INTERVAL)


# Broadcast View Updates
def broadcast_view_update(replica, action):
    """
    Broadcasts view updates (PUT or DELETE) to other replicas.
    """
    if action == "DELETE" and replica_state[replica] != "unreachable":
        print(f"Skipping DELETE for {replica}, as it is not marked unreachable.")
        return

    for target in list(view):
        if target != self_address:
            retries = 0
            while retries < MAX_RETRIES:
                try:
                    if action == "DELETE":
                        response = requests.delete(
                            f"http://{target}/view",
                            json={"socket-address": replica},
                            timeout=HEALTH_CHECK_TIMEOUT
                        )
                    elif action == "PUT":
                        response = requests.put(
                            f"http://{target}/view",
                            json={"socket-address": replica},
                            timeout=HEALTH_CHECK_TIMEOUT
                        )
                    if response.status_code in [200, 201]:
                        break  # Break the loop if successful
                except Exception as e:
                    retries += 1
                    print(f"Retrying {action} broadcast to {target} for {replica} (Attempt {retries}/{MAX_RETRIES})")
                    time.sleep(RETRY_INTERVAL)
            else:
                print(f"Failed to {action} {replica} to {target} after {MAX_RETRIES} retries.")

# Synchronize New Replica
def synchronize_new_replica(new_replica):
    try:
        data = {"store": kvs_store, "metadata": causal_metadata}
        sync_response = requests.post(f"http://{new_replica}/kvs/sync", json=data, timeout=3)
        if sync_response.status_code == 200:
            print(f"Synchronized new replica {new_replica}")
        else:
            print(f"Failed to synchronize replica {new_replica}: {sync_response.status_code}")
    except Exception as e:
        print(f"Error during synchronization with {new_replica}: {e}")

# View Management
@app.route('/view', methods=['PUT', 'GET', 'DELETE'])
def handle_view():
    global view
    if request.method == 'PUT':
        data = request.json
        addr = data.get("socket-address")
        if addr in view:
            return jsonify({"result": "already present"}), 200

        view.add(addr)
        print(f"Added {addr} to the view: {view}")
        broadcast_view_update(addr, "PUT")
        synchronize_new_replica(addr)
        return jsonify({"result": "added"}), 201

    elif request.method == 'GET':
        return jsonify({"view": list(view)}), 200

    elif request.method == 'DELETE':
        data = request.json
        addr = data.get("socket-address")
        if addr not in view:
            return jsonify({"error": "View has no such replica"}), 404
        view.remove(addr)
        broadcast_view_update(addr, "DELETE")
        return jsonify({"result": "deleted"}), 200

# Key-Value Store Operations
@app.route('/kvs/<key>', methods=['PUT', 'GET', 'DELETE'])
def handle_kvs(key):
    if request.method == 'PUT':
        data = request.json
        value = data.get('value')
        incoming_metadata = data.get('causal-metadata')

        if value is None:
            return jsonify({"error": "PUT request does not specify a value"}), 400
        if len(key) > 50:
            return jsonify({"error": "Key is too long"}), 400

        if incoming_metadata:
            # Check if causal dependencies are satisfied
            if not causal_metadata_satisfied(key, incoming_metadata):
                return jsonify({"error": "Causal dependencies not satisfied; try again later"}), 503

        # Update the value
        existing_value = kvs_store.get(key)
        kvs_store[key] = value

        # Update causal metadata
        if key not in causal_metadata:
            causal_metadata[key] = {}
        # Increment our own counter
        causal_metadata[key][self_address] = causal_metadata[key].get(self_address, 0) + 1

        # Prepare response causal-metadata
        response_metadata = causal_metadata[key]

        # Broadcast the update to other replicas
        threading.Thread(target=broadcast_key_update, args=(key, value, causal_metadata[key])).start()

        result = "created" if existing_value is None else "replaced"
        return jsonify({"result": result, "causal-metadata": response_metadata}), 201 if result == "created" else 200

    elif request.method == 'GET':
        incoming_metadata = request.json.get('causal-metadata') if request.json else None
        if key not in kvs_store:
            return jsonify({"error": "Key does not exist"}), 404
        if incoming_metadata:
            if not causal_metadata_satisfied(key, incoming_metadata):
                return jsonify({"error": "Causal dependencies not satisfied; try again later"}), 503
        return jsonify({"result": "found", "value": kvs_store[key], "causal-metadata": causal_metadata[key]}), 200

    elif request.method == 'DELETE':
        incoming_metadata = request.json.get('causal-metadata') if request.json else None
        if key not in kvs_store:
            return jsonify({"error": "Key does not exist"}), 404
        if incoming_metadata:
            if not causal_metadata_satisfied(key, incoming_metadata):
                return jsonify({"error": "Causal dependencies not satisfied; try again later"}), 503
        del kvs_store[key]
        # Update causal metadata
        if key not in causal_metadata:
            causal_metadata[key] = {}
        causal_metadata[key][self_address] = causal_metadata[key].get(self_address, 0) + 1

        # Broadcast the deletion to other replicas
        threading.Thread(target=broadcast_key_update, args=(key, None, causal_metadata[key])).start()

        return jsonify({"result": "deleted", "causal-metadata": causal_metadata[key]}), 200

def broadcast_key_update(key, value, metadata):
    for replica in list(view):
        if replica != self_address:
            retries = 0
            while retries < MAX_RETRIES:
                try:
                    response = requests.put(
                        f"http://{replica}/kvs/{key}",
                        json={"value": value, "causal-metadata": metadata},
                        timeout=3,
                    )
                    if response.status_code not in [200, 201]:
                        print(f"Failed to update {key} at {replica}: {response.status_code}")
                    break  # Break the loop if successful
                except requests.exceptions.RequestException as e:
                    retries += 1
                    print(f"Error broadcasting {key} to {replica}: {e} (Attempt {retries}/{MAX_RETRIES})")
                    time.sleep(RETRY_INTERVAL)
            else:
                print(f"Failed to broadcast {key} to {replica} after {MAX_RETRIES} retries.")

def causal_metadata_satisfied(key, incoming_metadata):
    local_metadata = causal_metadata.get(key, {})
    if incoming_metadata is None:
        return True  # If no causal-metadata provided, consider dependencies satisfied
    for node, count in incoming_metadata.items():
        if local_metadata.get(node, 0) < count:
            return False
    return True

# Anti-Entropy Thread
def anti_entropy():
    """
    Periodically synchronizes data and view state with other replicas.
    """
    while True:
        for replica in list(view):
            if replica != self_address and replica_state[replica] == "healthy":
                try:
                    response = requests.get(f"http://{replica}/kvs/sync", timeout=3)
                    if response.status_code == 200:
                        data = response.json()
                        merge_stores(data['store'], data['metadata'])
                        print(f"Synchronized with {replica}")
                    else:
                        print(f"Failed to sync with {replica}: {response.status_code}")
                except Exception as e:
                    print(f"Error during anti-entropy with {replica}: {e}")
        time.sleep(ANTI_ENTROPY_INTERVAL)


def merge_stores(remote_store, remote_metadata):
    for key in remote_store:
        if key not in kvs_store:
            kvs_store[key] = remote_store[key]
            causal_metadata[key] = remote_metadata[key]
        else:
            # Compare vector clocks
            local_vc = causal_metadata[key]
            remote_vc = remote_metadata[key]
            comparison = vector_clock_compare(remote_vc, local_vc)
            if comparison == 'gt':
                kvs_store[key] = remote_store[key]
                causal_metadata[key] = remote_vc
            elif comparison == 'conflict':
                # Resolve conflict by choosing the highest sum of vector clock entries
                if sum(remote_vc.values()) > sum(local_vc.values()):
                    kvs_store[key] = remote_store[key]
                    causal_metadata[key] = remote_vc

def vector_clock_compare(vc1, vc2):
    """Compare two vector clocks.

    Returns 'eq' if vc1 == vc2,
            'gt' if vc1 > vc2,
            'lt' if vc1 < vc2,
            'conflict' if vc1 and vc2 are concurrent.
    """
    vc1_bigger = False
    vc2_bigger = False
    keys = set(vc1.keys()).union(vc2.keys())
    for k in keys:
        v1 = vc1.get(k, 0)
        v2 = vc2.get(k, 0)
        if v1 > v2:
            vc1_bigger = True
        elif v2 > v1:
            vc2_bigger = True
    if vc1_bigger and not vc2_bigger:
        return 'gt'
    elif vc2_bigger and not vc1_bigger:
        return 'lt'
    elif not vc1_bigger and not vc2_bigger:
        return 'eq'
    else:
        return 'conflict'

def fetch_and_merge_views():
    """
    Fetch views from all other replicas and merge them into the local view.
    """
    for target in list(view):
        if target != self_address:
            try:
                response = requests.get(f"http://{target}/view", timeout=3)
                if response.status_code == 200:
                    remote_view = set(response.json().get("view", []))
                    missing_replicas = remote_view - view
                    for replica in missing_replicas:
                        if replica_state[replica] == "unreachable":
                            print(f"Skipping re-addition of unreachable replica {replica}.")
                            continue
                        print(f"Adding missing replica {replica} to view")
                        view.add(replica)
                        replica_state[replica] = "healthy"
                        broadcast_view_update(replica, "PUT")
                    view.update(remote_view)
                    print(f"Fetched and merged view from {target}: {remote_view}")
            except Exception as e:
                print(f"Error fetching view from {target}: {e}")


def broadcast_startup_view():
    """
    Broadcast the initial view to all replicas to ensure consistency.
    """
    for target in list(view):
        if target != self_address:
            try:
                response = requests.put(
                    f"http://{target}/view",
                    json={"socket-address": self_address},
                    timeout=3,
                )
                if response.status_code in [200, 201]:
                    print(f"Successfully broadcasted view to {target}")
                else:
                    print(f"Failed to broadcast view to {target}: {response.status_code}")
            except Exception as e:
                print(f"Error broadcasting startup view to {target}: {e}")


# Health Endpoint
@app.route('/health', methods=['GET'])
def health():
    return "OK", 200

# Synchronization Endpoint
@app.route('/kvs/sync', methods=['GET', 'POST'])
def sync_store():
    if request.method == 'GET':
        return jsonify({"store": kvs_store, "metadata": causal_metadata}), 200
    elif request.method == 'POST':
        data = request.json
        merge_stores(data['store'], data['metadata'])
        return "Synchronized", 200

if __name__ == '__main__':
    threading.Thread(target=health_check, daemon=True).start()
    threading.Thread(target=anti_entropy, daemon=True).start()
    # Fetch and merge views from all replicas
    threading.Thread(target=broadcast_startup_view, daemon=True).start()
    threading.Thread(target=fetch_and_merge_views, daemon=True).start()

    app.run(host='0.0.0.0', port=8090)
