# et8550-relay: print from your phone

Phone apps (Epson Smart Panel, Epson Create, iOS/Android system print) send plain RGB over
AirPrint/IPP and let the printer's firmware do the colour. That firmware is tuned for Epson's own
ink, has no tone controls, and HDR phone photos arrive as their darker SDR base image, so shadows
often print blocked up. The relay routes phone prints through `et8550-native` instead: shadow lift,
720 dpi, verified job, proof before printing.

```
phone browser --HTTPS (tailnet only)--> tailscale serve --> 127.0.0.1:8114 et8550-relay
      --> et8550-native --dry-run --preview  (render + verify, shows proof)
      --> [Print] --> lp -o raw  --> printer
```

Stdlib Python only. Needs `et8550-native`'s own dependencies (ImageMagick 7 with HEIC support for
iPhone originals, CUPS queue `EPSON-ET-8550-escpr2` or `ET8550_QUEUE`).

## Install (on the print server)

```sh
git clone https://github.com/spacewizard777/et8550-native ~/Projects/et8550-native
mkdir -p ~/.config/systemd/user ~/.local/state/et8550-relay
cp ~/Projects/et8550-native/relay/et8550-relay.service ~/.config/systemd/user/
systemctl --user edit et8550-relay        # [Service] Environment=RELAY_ALLOW_LOGINS=you@github
systemctl --user enable --now et8550-relay
tailscale serve --bg --https=8451 http://127.0.0.1:8114
```

Open `https://<host>.<tailnet>.ts.net:8451/` on the phone (Tailscale app connected) and add it to
the Home Screen.

## Security model

- Listens on loopback only; the only way in is `tailscale serve`, which is tailnet-only and sets
  `Tailscale-User-Login`. Requests without that header get 403; `RELAY_ALLOW_LOGINS` narrows it to
  named users. (Local processes on the server could forge the header: the server is the trust root.)
- Every form value is whitelisted; the upload is saved under a random job id and never reaches a
  shell. Rendering always runs with `--dry-run`; only the Print button sends, once per job.
- Jobs are deleted after 24 h. The service runs with `ProtectSystem=strict`, read-only home except
  its spool.
