# Connect Gmail (once)

This lets the bot email finished reports from your own Gmail account. The only permission it asks for is to **send**: it cannot read, search or delete your mail. Until this is done, the bot gives you the PDF to send yourself.

Sign in to Google with the account the reports should come from, and use that same account in every step. Google changes its pages from time to time, so a button may be named slightly differently.

## 1. Create the app

Google's **Personal** mode is made for an app that only you use. Its sign-in does not expire every week, and there is no "unverified app" warning. It cannot be changed to another mode later, and nobody else can sign in to it.

1. Open <https://console.cloud.google.com/auth/overview/personal>.
2. Follow the page to create the project and its client. If it asks for the application type, choose **Desktop app**.
3. Download the client as a JSON file.

## 2. Turn on the Gmail API

Open <https://console.cloud.google.com/apis/enableflow;apiid=gmail.googleapis.com>, check that the project from step 1 is selected, and enable it.

## 3. Put the file in the project

Rename the downloaded file to `credentials.json` and put it in a folder named `secrets` inside the project. Git ignores that whole folder. Never share it or paste it into a chat.

## 4. Sign in

Double-click `scripts\connect_gmail.cmd`, or run `python -m referee_report_agent.mailer`. Your browser opens: choose your account and allow the app to send email. This creates `secrets/token.json`, which is also private.

Restart the bot. The review now has a **Send** button.

## If Personal mode is not offered

1. In the Google Cloud console, create a project and turn on the Gmail API (step 2).
2. Open **Google Auth platform**, click **Get started**, and fill in the app name and your email. Under **Audience**, choose **External**.
3. Under **Audience**, click **Publish app**, so that the status is **In production**. While it is **Testing**, the sign-in expires after 7 days.
4. Under **Clients**, click **Create client**, choose **Desktop app**, and download the JSON file. Continue with step 3 above.

With this route Google warns that it has not verified the app. That is expected, because it is your own app.

## To disconnect

Delete `secrets/token.json`, and remove the app's access at <https://myaccount.google.com/connections>.
