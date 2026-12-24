# On your phone

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/list-and-chat-dark.webp"><img src="pictures/list-and-chat-light.webp" alt="A phone with the list of chats, and a second one with a chat open." width="640"></picture>
</p>

## 1. Pick an address

**Only at home.** The setup looks up the address of your computer in your Wi-Fi and asks if it's right. Press Enter. To see it again, run `ipconfig getifaddr en0` on a Mac, or `hostname -I` on Linux and take the first one.

**On the train, too.** Install [Tailscale](https://tailscale.com/download) on your computer and your phone, best before the setup, and log in with the same account. It connects your own devices, and nothing is open to the internet. Run `tailscale ip -4` on the computer. The address begins with 100. Type it in when the setup asks for "This computer's address in your network", and use it at home, too.

The certificate fits one address and lasts a year. For another address, or when the year is over, make a new one:

```bash
cd ~/tidier
rm certs/selfsigned.*
./setup.sh
```

Your settings and your password stay as they are. On a phone that knew the old certificate, take that one off first, then go through step 2 again.

## 2. Open it

Open `https://ADDRESS:8439` in Safari or Chrome. Your phone will warn you, because the certificate was made on your own computer and your phone hasn't met it yet. Go on anyway and tap **Set it up**, the link below the password field. The page behind it takes you through the rest. If it says "In the certificate", go straight to its Step 2. If it says "Not in the certificate yet", make a new one with the commands above.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-login-dark.webp"><img src="pictures/guide-login-light.webp" alt="The login page. Below the password it says: First time on this device? Set it up." width="392" align="top"></picture>
</p>

An iPhone has one more switch, and it's easy to miss: Settings, General, About, Certificate Trust Settings. Turn on the entry called "tidier" or "mkcert". Without it the app gets stuck on "Reconnecting" sooner or later.

Don't copy the `certs` folder anywhere. Whoever has the key in it could pretend to be any website to your phone. To take the certificate off again, look under Settings, General, VPN & Device Management on an iPhone. On Android, search the settings for "certificate".

## 3. Make it an app

On an iPhone, tap Share in Safari, then **Add to Home Screen**. On Android, tap the three dots in Chrome, then **Install app**.

Open it from there and tap the bell at the top of Chats to get notifications.

## Another computer

It works in any browser. To get rid of the warning, open `https://ADDRESS:8439/api/cert` and run one of these where the file is. If it's called `tidier-ca.crt`, change the name in the command.

```bash
# Mac
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain tidier.crt
# Windows, as administrator
certutil -addstore Root tidier.crt
```

On Linux, search the settings of your browser for "certificates" and import the file there, as one you trust for websites.

## Keep it running

Your computer has to stay on and awake, because that's where the agents run. If you didn't let the setup start Tidier with the computer, run `./tidier startup` in `~/tidier` once. It may show you one more command to copy.

If you lose your phone, sign it out from another device: Monitor & Settings, Security, Signed-in devices.

## What leaves your computer

Your chats and files stay where they are. What goes out:

- whatever Claude Code sends anyway
- a question to Anthropic about how much of your plan is used
- notifications, by way of Apple, Google or your browser's maker
- a request for the app's icons, and the ping below
- a question to GitHub once a day, if there is a new version. `TIDIER_UPDATES=0` in `.env` stops that
- with an OpenAI key, recordings and pieces of your text, for example to write a title

Claude Duet and Dropbox get something only if you turn them on.

### The ping

It tells me that somebody uses this. In it are a random number for your install, the version, your system (Mac or Linux) and the time. It goes out at every start and once a day. You can turn it off under Monitor & Settings, at "Tell me you use it". To stop it before the very first one, run this before the setup:

```bash
mkdir -p ~/.tidier && echo "telemetry: false" > ~/.tidier/config.yaml
```
