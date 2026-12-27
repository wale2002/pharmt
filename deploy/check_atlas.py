"""Check an Atlas connection supplied through MONGODB_URI without printing secrets."""

import os
import sys
from urllib.parse import urlsplit


def validate_uri(uri):
    if not uri:
        raise ValueError("Set MONGODB_URI privately before checking Atlas.")
    if "<db_password>" in uri or "YOUR_URL_ENCODED_PASSWORD" in uri:
        raise ValueError("Replace the password placeholder in MONGODB_URI.")
    parsed = urlsplit(uri)
    if parsed.scheme != "mongodb+srv" or not parsed.username or not parsed.password or not parsed.hostname:
        raise ValueError("MONGODB_URI must be a complete mongodb+srv connection string.")
    if not parsed.hostname.endswith(".mongodb.net"):
        raise ValueError("MONGODB_URI must point to a MongoDB Atlas host.")
    if not parsed.path.strip("/"):
        raise ValueError("MONGODB_URI must include a database name after the host.")
    return uri


def main():
    try:
        uri = validate_uri(os.environ.get("MONGODB_URI", ""))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError
    except ImportError:
        print("Install the MongoDB Python driver: python -m pip install 'pymongo[srv]>=4,<5'", file=sys.stderr)
        return 2
    try:
        with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
            client.admin.command("ping")
    except PyMongoError as exc:
        print(f"Atlas connection failed ({type(exc).__name__}). Check the password and Atlas network access list.", file=sys.stderr)
        return 1
    print("Atlas connection succeeded. The application still uses SQLite until the MongoDB backend port is complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
