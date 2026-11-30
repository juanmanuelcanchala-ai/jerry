// Prueba sin Meet: pc1 manda el pitido del micrófono falso, pc2 lo recibe y lo graba como el bot. Imprime bytes y guarda el webm.
const { chromium } = require("playwright");
const fs = require("fs");
const [, , salida, ...extra] = process.argv;
(async () => {
  const b = await chromium.launch({ executablePath: "/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome", headless: false,
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required", ...extra] });
  const p = await (await b.newContext()).newPage();
  await p.route("https://prueba.local/**", (r) => r.fulfill({ contentType: "text/html", body: "<html><body>ok</body></html>" }));
  await p.goto("https://prueba.local/");
  const b64 = await p.evaluate(async () => {
    const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
    const pc1 = new RTCPeerConnection(), pc2 = new RTCPeerConnection();
    pc1.onicecandidate = (e) => e.candidate && pc2.addIceCandidate(e.candidate);
    pc2.onicecandidate = (e) => e.candidate && pc1.addIceCandidate(e.candidate);
    const remota = new Promise((r) => (pc2.ontrack = (e) => r(e.track)));
    mic.getTracks().forEach((t) => pc1.addTrack(t, mic));
    await pc1.setLocalDescription(await pc1.createOffer()); await pc2.setRemoteDescription(pc1.localDescription);
    await pc2.setLocalDescription(await pc2.createAnswer()); await pc1.setRemoteDescription(pc2.localDescription);
    const t = await remota;
    const st = new MediaStream([t]);
    const el = new Audio(); el.srcObject = st; el.muted = false; el.play().catch(() => {});
    const rec = new MediaRecorder(st, { mimeType: "audio/webm;codecs=opus" }); const partes = [];
    rec.ondataavailable = (e) => partes.push(e.data); rec.start(1000);
    await new Promise((r) => setTimeout(r, 6000)); rec.stop(); await new Promise((r) => (rec.onstop = r));
    const buf = new Uint8Array(await new Blob(partes).arrayBuffer()); let s = "";
    for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    return btoa(s);
  });
  fs.writeFileSync(salida, Buffer.from(b64, "base64"));
  await b.close();
})();
