# Lab Assignment 7: The Exam System in One Command

## Start Command
docker compose up --build -d

## Verification Commands
docker compose ps
docker images
curl.exe -i http://localhost:8002/health/ready
docker compose up -d --scale notifier=3
docker compose logs notifier --tail 50
