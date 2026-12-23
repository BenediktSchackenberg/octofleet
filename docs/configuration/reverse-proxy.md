# Reverse proxy and HTTPS

Without a proxy, the UI answers on `http://<server>:3000` and the API on `http://<server>:8080`. Everything works there, but passwords, sessions and keys cross the network unencrypted. Use a reverse proxy with TLS in production.

## Set up the proxy

1. Configure the proxy, for example nginx as below.
2. Leave `BROWSER_API_URL` empty. The UI then calls the API on its own address.
3. Set these values in `.env` and run `docker compose up -d`:

   ```bash
   CORS_ORIGINS=https://octofleet.example.com
   TRUSTED_PROXIES=<address of the proxy as the backend sees it>
   ```

4. Open `https://octofleet.example.com`, not port 3000.

Agents can stay on `http://<server>:8080` as long as the port is reachable. To move them, use `https://octofleet.example.com` as their API address. The nodes must trust the certificate.

## nginx example

```nginx
server {
    listen 443 ssl;
    http2 on;                         # nginx 1.25.1 or newer; older: listen 443 ssl http2;
    server_name octofleet.example.com;

    ssl_certificate     /etc/ssl/certs/octofleet.pem;
    ssl_certificate_key /etc/ssl/private/octofleet.key;

    # Web UI
    location / {
        proxy_pass http://localhost:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # API: no path after the port, so /api/v1/... stays unchanged
    location /api/ {
        proxy_pass http://localhost:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;          # live data and progress
        proxy_read_timeout 1h;
        client_max_body_size 5g;      # package uploads (OCTOFLEET_MAX_FILE_SIZE)
    }

    # WebSockets: shell, screen, terminal
    location ~ ^/api/v1/(shell|screen|terminal)/ws/ {
        proxy_pass http://localhost:8080;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 1h;
    }
}
```

## Client addresses in the audit log

Behind a proxy, the backend sees the address of the proxy. With `TRUSTED_PROXIES`, it takes the client's address from the `X-Forwarded-For` header. The header is read from the right, so a client cannot fake its address.

## Turn on HTTP/2

Over HTTP/1.1, a browser opens at most 6 connections to one address. Every open live view holds one of them. With many tabs, [pages stay on *Loading*](../TROUBLESHOOTING.md#pages-stay-loading-while-several-tabs-are-open).

HTTP/2 uses one shared connection and removes the limit. The nginx example turns it on; Caddy and Traefik use it for HTTPS by default. Ports 3000 and 8080 only support HTTP/1.1.

## What changes with HTTPS

| | HTTP on ports 3000 and 8080 | HTTPS through the proxy |
|---|---|---|
| Passwords, sessions, API keys | unencrypted | encrypted |
| Connections per browser | at most 6 | one shared connection with HTTP/2 |
| Notifications about agents | one connection for all tabs | the same |
| Copy buttons | use the browser's older copy command | use the clipboard API |
| Browser features that need a secure address | not available, the UI does not need them | available |

Browsers treat only `https://` and `http://localhost` as secure, whatever the network.
