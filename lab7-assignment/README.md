# Lab Assignment 7: The Exam System in One Command

## Start Command
```powershell
docker compose up --build -d
```

## Current docker compose ps (After Scaling notifier=3)
```text
NAME                             IMAGE                          COMMAND                  SERVICE        CREATED          STATUS                    PORTS
lab7-assignment-notifier-1       lab7-assignment-notifier       "python notifier_worظخ"   notifier       8 minutes ago    Up 8 minutes              
lab7-assignment-notifier-2       lab7-assignment-notifier       "python notifier_worظخ"   notifier       5 minutes ago    Up 5 minutes              
lab7-assignment-notifier-3       lab7-assignment-notifier       "python notifier_worظخ"   notifier       5 minutes ago    Up 5 minutes              
lab7-assignment-rabbitmq-1       rabbitmq:3-management          "docker-entrypoint.sظخ"   rabbitmq       34 minutes ago   Up 34 minutes (healthy)   0.0.0.0:15672->15672/tcp, [::]:15672->15672/tcp
lab7-assignment-room-booking-1   lab7-assignment-room-booking   "uvicorn room_bookinظخ"   room-booking   8 minutes ago    Up 21 seconds (healthy)   8001/tcp
lab7-assignment-scheduler-1      lab7-assignment-scheduler      "uvicorn scheduler_sظخ"   scheduler      8 minutes ago    Up 8 minutes (healthy)    0.0.0.0:8002->8002/tcp, [::]:8002->8002/tcp
lab7-assignment-timetable-1      lab7-assignment-timetable      "python timetable_seظخ"   timetable      8 minutes ago    Up 8 minutes
```

## Step 3: Stop & Recover room-booking
- Stop output:
```text
docker :  Container lab7-assignment-room-booking-1 Stopping 
At line:2 char:13
+ $stopOut = (docker compose stop room-booking 2>&1 | Out-String).Trim( ...
+             ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: ( Container lab7...ing-1 Stopping :String) [], Remo 
   teException
    + FullyQualifiedErrorId : NativeCommandError
 
 Container lab7-assignment-room-booking-1 Stopped
```
- docker compose ps while stopped:
```text
NAME                          IMAGE                       COMMAND                  SERVICE     CREATED          STATUS                    PORTS
lab7-assignment-notifier-1    lab7-assignment-notifier    "python notifier_worظخ"   notifier    7 minutes ago    Up 7 minutes              
lab7-assignment-notifier-2    lab7-assignment-notifier    "python notifier_worظخ"   notifier    4 minutes ago    Up 4 minutes              
lab7-assignment-notifier-3    lab7-assignment-notifier    "python notifier_worظخ"   notifier    4 minutes ago    Up 4 minutes              
lab7-assignment-rabbitmq-1    rabbitmq:3-management       "docker-entrypoint.sظخ"   rabbitmq    33 minutes ago   Up 33 minutes (healthy)   0.0.0.0:15672->15672/tcp, [::]:15672->15672/tcp
lab7-assignment-scheduler-1   lab7-assignment-scheduler   "uvicorn scheduler_sظخ"   scheduler   7 minutes ago    Up 7 minutes (healthy)    0.0.0.0:8002->8002/tcp, [::]:8002->8002/tcp
lab7-assignment-timetable-1   lab7-assignment-timetable   "python timetable_seظخ"   timetable   7 minutes ago    Up 7 minutes
```
- GET /health/ready on scheduler while room-booking is stopped:
```text
HTTP/1.1 200 OK
date: Mon, 21 Dec 2026 09:45:12 GMT
server: uvicorn
content-length: 18
content-type: application/json
x-request-id: 47ea198b-d7b8-4de3-aeac-eb1b54e2b5b9

{"status":"ready"}
```
- docker compose ps after recovery:
```text
NAME                             IMAGE                          COMMAND                  SERVICE        CREATED          STATUS                    PORTS
lab7-assignment-notifier-1       lab7-assignment-notifier       "python notifier_worظخ"   notifier       8 minutes ago    Up 8 minutes              
lab7-assignment-notifier-2       lab7-assignment-notifier       "python notifier_worظخ"   notifier       5 minutes ago    Up 5 minutes              
lab7-assignment-notifier-3       lab7-assignment-notifier       "python notifier_worظخ"   notifier       5 minutes ago    Up 5 minutes              
lab7-assignment-rabbitmq-1       rabbitmq:3-management          "docker-entrypoint.sظخ"   rabbitmq       34 minutes ago   Up 34 minutes (healthy)   0.0.0.0:15672->15672/tcp, [::]:15672->15672/tcp
lab7-assignment-room-booking-1   lab7-assignment-room-booking   "uvicorn room_bookinظخ"   room-booking   8 minutes ago    Up 15 seconds (healthy)   8001/tcp
lab7-assignment-scheduler-1      lab7-assignment-scheduler      "uvicorn scheduler_sظخ"   scheduler      8 minutes ago    Up 8 minutes (healthy)    0.0.0.0:8002->8002/tcp, [::]:8002->8002/tcp
lab7-assignment-timetable-1      lab7-assignment-timetable      "python timetable_seظخ"   timetable      8 minutes ago    Up 8 minutes
```
- GET /health/ready after recovery:
```text
HTTP/1.1 200 OK
date: Mon, 21 Dec 2026 09:45:28 GMT
server: uvicorn
content-length: 18
content-type: application/json
x-request-id: 5ebd5ad9-e8a3-418e-8cf1-bf3342e1cf43

{"status":"ready"}
```

## Step 4: Scaling & Logs
- notifier logs (--tail 60):
```text
notifier-2  | [notifier-1] Consuming notifications (fail_rate=0.3)...
notifier-1  | [notifier-1] Consuming notifications (fail_rate=0.3)...
notifier-3  | [notifier-1] Consuming notifications (fail_rate=0.3)...
```
- room-booking=3 test output:
```text
docker :  Container lab7-assignment-notifier-1 Running 
At line:14 char:18
+ ... mScaleOut = (docker compose up -d --scale room-booking=3 2>&1 | Out-S ...
+                  ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: ( Container lab7...fier-1 Running :String) [], Remo 
   teException
    + FullyQualifiedErrorId : NativeCommandError
 
 Container lab7-assignment-timetable-1 Running 
 Container lab7-assignment-rabbitmq-1 Running 
 Container lab7-assignment-room-booking-1 Running 
 Container lab7-assignment-scheduler-1 Running 
 Container lab7-assignment-notifier-2 Stopping 
 Container lab7-assignment-room-booking-3 Creating 
 Container lab7-assignment-notifier-3 Stopping 
 Container lab7-assignment-room-booking-2 Creating 
 Container lab7-assignment-room-booking-2 Created 
 Container lab7-assignment-room-booking-3 Created 
 Container lab7-assignment-notifier-3 Stopped 
 Container lab7-assignment-notifier-3 Removing 
 Container lab7-assignment-notifier-2 Stopped 
 Container lab7-assignment-notifier-2 Removing 
 Container lab7-assignment-notifier-3 Removed 
 Container lab7-assignment-notifier-2 Removed 
 Container lab7-assignment-rabbitmq-1 Waiting 
 Container lab7-assignment-room-booking-2 Starting 
 Container lab7-assignment-rabbitmq-1 Healthy 
 Container lab7-assignment-room-booking-2 Started 
 Container lab7-assignment-room-booking-3 Starting 
 Container lab7-assignment-room-booking-3 Started 
 Container lab7-assignment-room-booking-1 Waiting 
 Container lab7-assignment-room-booking-2 Waiting 
 Container lab7-assignment-room-booking-3 Waiting 
 Container lab7-assignment-room-booking-1 Healthy 
 Container lab7-assignment-room-booking-2 Healthy 
 Container lab7-assignment-room-booking-3 Healthy
```
- docker compose ps during room-booking scale test:
```text
NAME                             IMAGE                          COMMAND                  SERVICE        CREATED          STATUS                    PORTS
lab7-assignment-notifier-1       lab7-assignment-notifier       "python notifier_worظخ"   notifier       8 minutes ago    Up 8 minutes              
lab7-assignment-rabbitmq-1       rabbitmq:3-management          "docker-entrypoint.sظخ"   rabbitmq       34 minutes ago   Up 34 minutes (healthy)   0.0.0.0:15672->15672/tcp, [::]:15672->15672/tcp
lab7-assignment-room-booking-1   lab7-assignment-room-booking   "uvicorn room_bookinظخ"   room-booking   8 minutes ago    Up 32 seconds (healthy)   8001/tcp
lab7-assignment-room-booking-2   lab7-assignment-room-booking   "uvicorn room_bookinظخ"   room-booking   10 seconds ago   Up 6 seconds (healthy)    8001/tcp
lab7-assignment-room-booking-3   lab7-assignment-room-booking   "uvicorn room_bookinظخ"   room-booking   10 seconds ago   Up 6 seconds (healthy)    8001/tcp
lab7-assignment-scheduler-1      lab7-assignment-scheduler      "uvicorn scheduler_sظخ"   scheduler      8 minutes ago    Up 8 minutes (healthy)    0.0.0.0:8002->8002/tcp, [::]:8002->8002/tcp
lab7-assignment-timetable-1      lab7-assignment-timetable      "python timetable_seظخ"   timetable      8 minutes ago    Up 8 minutes
```
- Notes:
  - Image size: ~208MB per service image (lab7-assignment-*), rebuild after patching health routes took ~9.2s with layer cache reuse.
  - room-booking cannot safely serve as 3 stateless replicas today if bookings/state live in memory per container; it requires shared storage (e.g., PostgreSQL/Redis) and consistent locking.


## Final Verification Snapshot (2026-12-22 14:20)
- Verified files in `lab7-assignment`:
```text
.dockerignore, .env, compose.yaml, Dockerfile, exams.py, exams_batch.csv, messaging.py, notifier.py, notifier_worker.py, observability.py, peek_dead.py, README.md, requirements.txt, room_booking_service.py, run_lab5_experiment.py, run_lab6_batch.py, run_step4_sim.py, scheduler_service.py, stats.py, timetable_service.py, validation.py
```
- Current `docker compose ps`:
```text
docker : failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; 
check if the path is correct and if the daemon is running: open 
//./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.
At line:5 char:11
+ $psNow = (docker compose -f (Join-Path $labDir 'compose.yaml') ps 2>& ...
+           ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: (failed to conne...file specified.:String) [], Remo 
   teException
    + FullyQualifiedErrorId : NativeCommandError
```
- Current `GET /health/ready`:
```text

```
- Security check: `.env` and `exams_batch.csv` remain local/untracked.
