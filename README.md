# SOS police alert prototype

Folder layout
    run.py             start the app
    server.py          backend (Flask)
    requirements.txt
    Dockerfile
    web/
        index.html     citizen page (SOS button)
        police.html    police dashboard
        common.js
        style.css

Run
    pip install -r requirements.txt
    python run.py

Open
    Citizen page:      http://localhost:5000
    Police dashboard:  http://localhost:5000/police.html   (passcode: police123)

Docker
    docker build -t police-alert .
    docker run -p 5000:5000 -e STATION_PASSCODE=mysecret police-alert

Change the passcode (Windows PowerShell):
    $env:STATION_PASSCODE="mysecret"; python run.py

How it works
    1. Citizen presses SOS (5 second countdown to cancel). No name or phone needed.
    2. The nearest police station gets the request with the citizen's live location.
    3. The station must press Accept or Decline. No answer in 60 s, or a decline,
       sends it to the next nearest station (up to 3).
    4. Location keeps updating while the SOS is active.

Requests are kept in memory and cleared when the server restarts.
Prototype only. In a real emergency call your local emergency number (112 in India).
