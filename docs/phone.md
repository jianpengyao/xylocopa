# On your phone

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/list-and-chat-dark.webp"><img src="pictures/list-and-chat-light.webp" alt="A phone with the list of chats, and a second one with a chat open." width="640"></picture>
</p>

## 1. Pick an address

**Only at home.** Your phone finds the computer over your own Wi-Fi. The setup looks up the address and asks if it's right. Press Enter. To see it again, run `ipconfig getifaddr en0` on a Mac, or `hostname -I` on Linux and take the first one.

**On the train, too.** Install [Tailscale](https://tailscale.com/download) on both, best before the setup, and log in with the same account. It connects your own devices to each other, and nothing is open to the internet. Then run `tailscale ip -4` on the computer. That's your address from now on, also at home. Type it in when the setup asks for "This computer's address in your network".

The certificate fits one address only. If you've already done the setup with another one, make a new certificate:

```bash
cd ~/tidier
rm certs/selfsigned.*
./setup.sh
```

Type in the new address when it asks. Your settings stay as they are.

## 2. Open it

Open `https://ADDRESS:8439` in Safari or Chrome. Your phone will warn you. The certificate was made on your own computer, and your phone hasn't met it yet. Go on anyway and tap **Set it up** below the password field. The page behind it takes you through the rest. If it says "Already in cert", go straight to its Step 2. The password is the one you chose in the setup. If you skipped that, you choose one now.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-login-dark.webp"><img src="pictures/guide-login-light.webp" alt="The login page. Below the password it says: First time on this device? Install CA certificate." width="392" align="top"></picture>
</p>

An iPhone has one more switch, and it's easy to miss: Settings, General, About, Certificate Trust Settings. Turn on the entry called "tidier" or "mkcert". Without it the app will get stuck on "Reconnecting" sooner or later.

The key for this certificate stays on your computer. Whoever has that key could pretend to be any website to your phone, so don't copy the `certs` folder anywhere. To take the certificate off your phone again, look under Settings, General, VPN & Device Management on an iPhone. On Android, search the settings for "certificate".

## 3. Make it an app

On an iPhone, tap Share in Safari, then **Add to Home Screen**. On Android, tap the three dots in Chrome, then **Install app**.

Open it from there and tap the bell at the top of Chats to get notifications. You get none for the chat you're looking at.

## Another computer

It works in any browser. To get rid of the warning, open `https://ADDRESS:8439/api/cert` and run one of these where the file is. If it's called `tidier-ca.crt`, change the name in the command.

```bash
# Mac
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain tidier.crt
# Linux
sudo cp tidier.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates
# Windows, as administrator
certutil -addstore Root tidier.crt
```

## Before you rely on it

It works with Claude Code only. Your computer has to stay on and awake, because that's where the agents run. If you didn't let the setup start Tidier with the computer, run `./tidier startup` in `~/tidier` once. It may show you one more command to copy.

If you lose your phone, sign it out from another device: Monitor & Settings, Signed-in devices.

## What leaves your computer

Your chats and files stay where they are. What goes out is whatever Claude Code sends anyway, a question to Anthropic about how much of your plan is used, notifications by way of Apple, Google or your browser's maker, a request for the app's icons, and the ping below. With an OpenAI key, recordings and pieces of your text go to OpenAI, for example to write a title. Claude Duet and Dropbox get something only if you turn them on.

### The ping

It tells me that somebody uses this. It has a random number for your install, the version, your system (Mac or Linux) and the time, and it goes out at every start and once a day. You can turn it off under Monitor & Settings. To stop it before the very first one, run this before the setup:

```bash
mkdir -p ~/.tidier && echo "telemetry: false" > ~/.tidier/config.yaml
```

---

Tidier used to be called Xylocopa. It is an independent project, not made by Anthropic.
