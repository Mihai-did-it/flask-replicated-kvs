# Flask Replicated Key-Value Store

A distributed key–value store built with Flask that maintains **causal consistency** between replicas using **vector clocks**.  
Each replica stores its own data, synchronizes periodically with others, and automatically recovers from temporary failures.  
The system is containerized with Docker and includes helper scripts for launching and testing multiple replicas.

---

## Overview
This project simulates a small-scale distributed data store similar to Dynamo-style systems.  
Each node runs an independent Flask instance that keeps track of:
- A **key-value store** (`/kvs/<key>`)
- A **vector clock** for causal metadata
- A **view** of other replicas  
Nodes share updates via HTTP and reconcile differences through background synchronization.

---

## Key Features
- **Causal Consistency:** Updates propagate respecting causal dependencies.  
- **Vector Clocks:** Track and merge updates across replicas.  
- **Automatic Anti-Entropy:** Nodes periodically sync to exchange missing data.  
- **Replica Management:** Add, remove, and heal replicas dynamically.  
- **Docker Integration:** Spin up multiple instances with a single command.  
- **Health Monitoring:** Continuous replica liveness checks.  

---

## API Endpoints

### `PUT /kvs/<key>`
Create or update a key.  
**Body:**
```json
{ "value": "example", "causal-metadata": {...} }