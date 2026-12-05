import os
from server import app

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    print(f"Citizen page:     http://localhost:{port}")
    print(f"Police dashboard: http://localhost:{port}/police.html")
    app.run(host=host, port=port)
