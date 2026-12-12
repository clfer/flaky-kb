// HTTP CONNECT proxy for the repro: tunnels the first PASS connections, then answers the CONNECT
// and resets the TCP connection, so the client's TLS read fails with "read ECONNRESET".
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';

const PASS = Number(process.env.PASS ?? 1);
const LOG = process.env.PROXY_LOG ?? '/tmp/proxy.log';
let n = 0;
const server = http.createServer((req, res) => { res.writeHead(405); res.end(); });
server.on('connect', (req, client, head) => {
    n++;
    const action = n <= PASS ? 'tunnel' : 'reset';
    fs.appendFileSync(LOG, `${new Date().toISOString()} #${n} CONNECT ${req.url} -> ${action}\n`);
    if (action === 'reset') {
        client.write('HTTP/1.1 200 Connection established\r\n\r\n');
        setTimeout(() => client.resetAndDestroy(), 20);
        return;
    }
    const [host, port] = req.url.split(':');
    const upstream = net.connect(Number(port), host, () => {
        client.write('HTTP/1.1 200 Connection established\r\n\r\n');
        upstream.write(head);
        upstream.pipe(client);
        client.pipe(upstream);
    });
    upstream.on('error', () => client.destroy());
    client.on('error', () => upstream.destroy());
});
server.listen(Number(process.env.PORT ?? 3128), '127.0.0.1', () => console.log('proxy ready'));
