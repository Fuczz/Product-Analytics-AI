"""End-to-end check for staff email sign-in against the running API.

Run in the API container:  docker compose exec api python -m scripts.check_staff_email
Creates a temporary staff account, exercises email login/update/validation, then deletes it.
"""
import os
import uuid

import httpx

BASE = os.getenv("CHECK_API_URL", "http://127.0.0.1:8000")
ADMIN = (os.getenv("CHECK_ADMIN_USER", "admin@moc.com"), os.getenv("CHECK_ADMIN_PASSWORD", "admin@123"))


def login(client: httpx.Client, identifier: str, password: str) -> httpx.Response:
    response = client.post("/auth/login", json={"username": identifier, "password": password})
    # The API also sets a staff session cookie and prefers it over the Bearer header;
    # drop it so each request below acts as the account named in its header.
    client.cookies.clear()
    return response


def main() -> None:
    suffix = uuid.uuid4().hex[:8]
    username, password = f"check_{suffix}", "CheckPass123!"
    email = f"Check.{suffix}@Example.TEST"
    with httpx.Client(base_url=BASE, timeout=15) as c:
        admin_token = login(c, *ADMIN).json()["token"]
        h = {"Authorization": f"Bearer {admin_token}"}
        try:
            r = c.post("/admin/users", headers=h, json={"username": username, "password": password,
                                                        "role": "marketing", "email": email})
            assert r.status_code == 200 and r.json()["email"] == email.lower(), r.text
            print("PASS: create stores the email lower-cased")

            for ident in (username, email, email.upper()):
                r = login(c, ident, password)
                assert r.status_code == 200, (ident, r.text)
            token = r.json()["token"]
            me = c.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
            assert me["username"] == username and me["email"] == email.lower(), me
            print("PASS: login by username or email (any case); /auth/me returns canonical username + email")

            assert login(c, email, "wrong-password").status_code == 401
            dup = c.post("/admin/users", headers=h, json={"username": f"dup_{suffix}", "password": password,
                                                          "role": "marketing", "email": email.upper()})
            assert dup.status_code == 409, dup.text
            clash = c.patch(f"/admin/users/{username}", headers=h, params={"email": "admin"})
            assert clash.status_code in (409, 422), clash.text
            bad = c.patch(f"/admin/users/{username}", headers=h, params={"email": "not-an-email"})
            assert bad.status_code == 422, bad.text
            print("PASS: wrong password 401, duplicate email 409, malformed email 422")

            new_email = f"new.{suffix}@example.test"
            r = c.patch(f"/admin/users/{username}", headers=h, params={"email": new_email})
            assert r.status_code == 200 and r.json()["email"] == new_email and r.json()["role"] == "marketing", r.text
            assert login(c, new_email, password).status_code == 200
            assert login(c, email, password).status_code == 401
            r = c.patch(f"/admin/users/{username}", headers=h, params={"role": "product"})
            assert r.json()["role"] == "product" and r.json()["email"] == new_email, r.text
            r = c.patch(f"/admin/users/{username}", headers=h, params={"email": ""})
            assert r.json()["email"] is None, r.text
            print("PASS: update email, role-only update keeps email, empty email clears it")

            users = {u["username"]: u for u in c.get("/admin/users", headers=h).json()}
            admin_name = c.get("/auth/me", headers=h).json()["username"]
            assert "email" in users[admin_name], users[admin_name]
            print("PASS: /admin/users includes email; admin email =", users[admin_name]["email"])
        finally:
            c.delete(f"/admin/users/{username}", headers=h)


if __name__ == "__main__":
    main()
