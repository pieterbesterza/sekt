// Legal documents. Have them reviewed by a South African attorney.
// Version strings must match backend/app/config.py (TERMS_VERSION / PRIVACY_VERSION).
import { BRAND } from "../config";

export type Section = { h: string; p: string[]; id?: string };
export type Doc = { title: string; version: string; intro: string; sections: Section[] };

const OP = `${BRAND.company} (a private company registered in South Africa), the owner and operator of ${BRAND.name}`;

export const terms: Doc = {
  title: "Terms of Use",
  version: "2026-11-23",
  intro: `These terms are an agreement between you and ${OP} ("SEKT", "we", "us") about your use of sektvideo.com and the SEKT apps (the "Service"). Please read them. If you don't agree, don't use the Service.`,
  sections: [
    { h: "1. The Service", p: [
      "SEKT has a Free plan and paid plans (Creator and Pro). Each plan has limits on how much you can upload, render, store and edit with AI; they are shown on the pricing page and in the app. We keep improving SEKT, so features can change. If a change takes away something you pay for, we'll tell you first. Nothing costs you money unless you choose a paid plan or buy credits at checkout.",
    ] },
    { h: "2. Who can use SEKT", p: [
      "You must be at least 18 years old. Accounts are personal: keep your sign-in details safe, don't share your account, and tell us at " + BRAND.support + " if you think someone else has used it. You're responsible for activity on your account.",
    ] },
    { h: "3. Your content stays yours", p: [
      "You keep all rights in the videos, audio, images, text and other material you upload or create (\"your content\"). You give us a limited, non-exclusive licence to host, copy, transcode, analyse, transcribe, edit and display your content only to provide the Service to you, including making previews and exports you ask for. This licence ends when you delete the content or your account, except for copies we must keep for a short time in backups or by law.",
      "We do not sell your content, use it for advertising, or use it to train AI models.",
    ] },
    { h: "4. Your promises about what you upload", p: [
      "Each time you upload, you confirm that you own the material or have permission to use it (including any music), and that the identifiable people in it have agreed to being filmed and edited. For anyone under 18, that means their parent or guardian has agreed. You also confirm that your content and your use of SEKT follow the law and our Acceptable Use Policy.",
      "We record this confirmation with the date, time and your IP address.",
    ] },
    { h: "5. AI editing and credits", p: [
      "AI editing uses Anthropic's Claude models, which we pay for. When you ask for an AI edit, we send Anthropic your request, the current edit plan, transcripts and short descriptions of your footage (not the video files themselves) so it can plan the edit. Instant edits and styles don't use AI.",
      "AI edits cost credits: one for a standard edit, two with the most capable model. You only spend credits when an AI edit changes your video; questions and edits that fail are free. New accounts get a small number of free credits once. Paid plans include a monthly allowance that refills each month and doesn't roll over. Credits you buy in packs stay on your account until you use them.",
      "Credits have no cash value, can't be transferred or exchanged for money, and end when your account is deleted. We may withdraw free credits that were obtained by abuse, such as creating several accounts. To keep the service running we may briefly pause AI editing during very high demand; no credits are used while it's paused.",
      "AI can make mistakes. Always watch your video before you publish it. You are responsible for what you publish.",
    ] },
    { h: "5A. Paid plans and payments", p: [
      "Paid plans are subscriptions that renew automatically each month or year until you cancel. Prices are shown in US dollars, plus sales tax or VAT where your country charges it. Payments are handled by Dodo Payments, which is the merchant of record for all our orders: it sells the plan or credit pack to you, takes payment, handles sales tax and VAT, and handles payment and refund requests together with us. We never see your full card details.",
      "You can cancel any time in Settings. Cancelling stops future payments, and your plan stays active until the end of the period you've paid for. You can get a full refund within 14 days of a payment if you've used no more than 10% of the AI credits it gave you, as set out in our Refund Policy at sektvideo.com/legal/refunds.",
      "If a renewal payment fails, your account moves to the free plan after a short grace period. Your projects stay; any storage above the free limit can't grow until you're back under it. We'll tell you before we change prices, and new prices apply from your next renewal.",
    ] },
    { h: "5B. Referral programme", id: "referrals", p: [
      "Every account gets an invite link. A friend who signs up with it as a new account gets free AI edits. When that friend first pays for a paid plan (Creator or Pro, monthly or yearly), you earn US$5. Credit packs and other one-off purchases don't count, and each friend counts once, however long they stay subscribed.",
      "Each reward is held for 30 days after the friend's payment. If that payment is refunded or charged back in that time, the reward is cancelled. You can earn rewards for up to 20 friends a month.",
      "Once you have at least US$20 ready, you can ask for a payout from the Refer and earn page. We check each request and pay it by hand by PayPal or Wise, in US dollars, usually within 14 days. You must give your full legal name, your country and an account in your own name. Money sent to the account details you gave can't be recovered by us.",
      "No referring yourself, accounts you control, or people who didn't really choose to join, and no spam, paid ads on the SEKT name, or misleading claims about SEKT. We may cancel rewards and close accounts that break these rules. Rewards are income: you are responsible for any tax on them.",
      "Rewards that are ready but not yet paid are lost if you delete your account, so ask for your payout first. We may change or end the programme with notice in the app; rewards you had already earned under the old rules are still paid.",
    ] },
    { h: "6. Acceptable use", p: [
      "You must follow our Acceptable Use Policy (sektvideo.com/legal/acceptable-use). In short: nothing illegal, nothing that infringes other people's rights, no sexual content involving minors, no non-consensual intimate imagery, no deceptive deepfakes of real people, and no misuse of the Service.",
    ] },
    { h: "7. Copyright complaints and repeat infringers", p: [
      "If you believe material on SEKT infringes your copyright, send a notice through sektvideo.com/legal/takedown or to " + BRAND.copyright + ". We handle notices under section 77 of the Electronic Communications and Transactions Act 25 of 2002 and, for US rights holders, the notice-and-takedown process of the US Digital Millennium Copyright Act. Knowingly false notices can make the sender liable for damages.",
      "If we remove your content after a notice, we'll tell you. You may respond if you believe the removal was a mistake. Accounts that receive three upheld complaints are terminated (our repeat-infringer policy).",
    ] },
    { h: "8. Illegal content", p: [
      "We have zero tolerance for child sexual abuse material. We remove it, preserve evidence, terminate the account and report it to the South African Police Service, the Film and Publication Board and other authorities as the law requires. Report anything illegal at sektvideo.com/report.",
    ] },
    { h: "9. Storage and deletion", p: [
      "Original uploads are deleted automatically after a set time: 7 days on the Free plan and 30 days on paid plans. Previews, analysis and exports stay until you delete them, the project or your account. Download your finished videos promptly. You can download a copy of your data and delete your account at any time in Settings.",
    ] },
    { h: "10. Suspension and ending your account", p: [
      "We may suspend or close accounts that break these terms or the law, or that put the Service or other people at risk. Where reasonable, we'll tell you why. You can stop using SEKT and delete your account at any time.",
    ] },
    { h: "11. Disclaimers and liability", p: [
      "The Service is provided \"as is\" and \"as available\". To the extent the law allows, we don't promise that it will be uninterrupted, error-free or suitable for a particular purpose, and we are not liable for indirect or consequential loss, lost profits or lost data. Nothing in these terms limits rights you have under the Consumer Protection Act 68 of 2008 or other law that can't be excluded.",
      "You agree to cover our reasonable costs from claims caused by content you upload or by your breach of these terms.",
    ] },
    { h: "12. Changes", p: [
      "We may update these terms. When we make material changes we'll ask you to accept the new version before you continue using SEKT.",
    ] },
    { h: "13. Law and contact", p: [
      "These terms are governed by the law of the Republic of South Africa, and South African courts have jurisdiction, without taking away any rights you have as a consumer where you live.",
      `Operator: ${BRAND.name} is owned and operated by ${BRAND.company}, a private company registered in South Africa. Website: ${BRAND.domain}. Email: ${BRAND.legal}. Our registration details and address for service of legal documents are available on request from ${BRAND.legal}.`,
    ] },
  ],
};

export const privacy: Doc = {
  title: "Privacy Policy",
  version: "2026-11-23",
  intro: `This policy explains what personal information ${OP}, collects through SEKT, why, who we share it with and your rights. We are the "responsible party" under the Protection of Personal Information Act 4 of 2013 (POPIA) and the "controller" under the GDPR where it applies.`,
  sections: [
    { h: "1. Contact", p: [
      `Questions, requests and complaints go to ${BRAND.privacy}. Our Information Officer can be reached at the same address.`,
    ] },
    { h: "2. What we collect", p: [
      "Account details: email address, name (if you give one), the sign-in method you use, and a user ID.",
      "Consent and safety records: when you accepted these documents and which versions, your rights confirmations for uploads, IP address, browser type, and audit records of security-relevant actions (for example sign-ins to sensitive settings, purchases or account deletion).",
      "Your content: the videos, audio and images you upload, plus what we derive from them to edit them. That includes transcripts with word timings, thumbnails, shot and quality measurements, and the position of faces in the frame (used only to frame shots; we do not identify who anyone is).",
      "Editing data: your chat messages, edit plans, versions and exports.",
      "AI usage and credits: which model was used, token counts and our cost per request, and a record of every credit added or spent, so we can run your balance and prevent abuse.",
      "Payments: your plan, subscription status, amounts, dates and Dodo Payments' payment references. Dodo Payments handles your card details; we never receive them.",
      "Technical logs: request logs including IP address, kept for security and troubleshooting.",
      "Messages you send us, such as copyright notices, abuse reports or support emails.",
    ] },
    { h: "3. Why we use it (and our legal basis)", p: [
      "To provide the Service you asked for, such as analysing, editing, previewing and exporting your videos (performance of our contract with you).",
      "To keep SEKT safe and lawful: preventing abuse, enforcing limits, handling copyright notices and reports, and meeting legal duties such as reporting child sexual abuse material (legal obligation and legitimate interests).",
      "To communicate with you about your account and important changes (contract and legitimate interests).",
      "Only if you allow it in the cookie notice: to measure which of our Google ads lead to sign-ups, so we stop paying for ads that don't work (your consent, which you can withdraw at any time in Settings).",
      "We do not sell personal information, show ads inside SEKT, or use your content to train AI models.",
    ] },
    { h: "4. Who we share it with", p: [
      "Google (Google Cloud and Firebase) hosts the Service: website, sign-in, database, file storage and processing. Your data is stored in Google's United States (us-central1) region.",
      "Anthropic receives your edit requests, edit plans, transcripts and footage summaries (not video files) when you use AI editing, as our service provider under our agreement with them.",
      "Dodo Payments is our merchant of record: it sells paid plans and credit packs to you, takes payment and handles sales tax. It receives what you enter at checkout, your name and your email address.",
      "Google Ads, only if you accept advertising cookies: Google's tag records that you arrived from one of our ads and whether you then created an account. Google receives your IP address, browser details and an ad-click identifier, under Google's privacy policy. It never receives your videos, projects or email address from us.",
      "Authorities, when the law requires it, for example to report illegal content or respond to a valid legal order.",
      "Professional advisers (such as lawyers), under confidentiality, if needed to protect our rights.",
    ] },
    { h: "5. Transfers outside South Africa", p: [
      "Because Google's servers for SEKT are in the United States, your information is transferred there. We rely on the contractual data-protection commitments in Google Cloud's terms and data processing addendum (POPIA section 72), and the equivalent safeguards for transfers from the EU or UK.",
    ] },
    { h: "6. How long we keep it", p: [
      "Original uploads: 7 days on the free plan, 30 days on paid plans. Analysis, previews and exports: until you delete them or your account. Account and editing data: until you delete your account. AI usage records: up to 24 months. Server logs: up to 30 days. Consent, takedown, report and strike records: up to 3 years, to handle disputes and meet legal duties. Payment records: 5 years, as tax law requires, even if you delete your account.",
    ] },
    { h: "7. Your rights", p: [
      "You can access and download your data (Settings → Download my data), correct it, delete your account and everything in it (Settings → Delete account), object to certain processing, and withdraw consent where we rely on it.",
      "You can also complain to South Africa's Information Regulator (inforegulator.org.za) or, if you are in the EU or UK, your local data protection authority. We'd appreciate the chance to sort it out first at " + BRAND.privacy + ".",
    ] },
    { h: "8. Children", p: [
      "SEKT is only for people aged 18 or older. If we learn that an account belongs to someone younger, we delete it. Footage of children may only be uploaded with their parent's or guardian's consent.",
    ] },
    { h: "9. Security", p: [
      "We use encryption in transit (HTTPS) and at rest, encrypt sensitive values with a separate key, require verified email addresses, apply strict access checks so that only you can reach your projects, and limit internal access to what's necessary. No system is perfectly secure. If a breach affects you, we will notify you and the Information Regulator as POPIA requires.",
    ] },
    { h: "10. Cookies and similar storage", p: [
      "We use essential storage to keep you signed in. With your permission we also use Google Ads cookies to measure our advertising; without it, they are never loaded. See the Cookies notice for details.",
    ] },
    { h: "11. Changes", p: [
      "If we change this policy materially, we'll ask you to review it before you continue.",
    ] },
  ],
};

export const aup: Doc = {
  title: "Acceptable Use Policy",
  version: "2026-10-27",
  intro: "SEKT is for editing your own footage. To keep it safe and legal, you may not use it to create, upload, store or share:",
  sections: [
    { h: "Never allowed", p: [
      "Child sexual abuse material, or any sexualised content involving anyone under 18. We report it to the authorities.",
      "Intimate or sexual images of anyone without their consent.",
      "Deceptive deepfakes: AI-made or manipulated video or voice of a real person, presented as real, without their consent. Satire and parody must be obviously labelled.",
      "Content that threatens, harasses, incites violence against or promotes hatred of people based on race, gender, religion, nationality, disability, sexual orientation or other protected characteristics.",
      "Terrorist or violent extremist content, and content that facilitates crimes.",
    ] },
    { h: "Respect other people's rights", p: [
      "Don't upload footage, music or material you don't have the rights to.",
      "Don't use SEKT to remove watermarks, get around Content ID or other protections, or re-upload other people's content as your own.",
      "Get consent from the identifiable people in your footage, and respect anyone who asks not to be filmed or published.",
    ] },
    { h: "Don't misuse the Service", p: [
      "No malware, hacking, probing or overloading SEKT, and no scraping.",
      "Don't use someone else's account. Don't create extra accounts to get around limits or a suspension, and don't resell access.",
    ] },
    { h: "Enforcement", p: [
      "We may remove content, suspend or close accounts, and report illegal activity. Report problems at sektvideo.com/report.",
    ] },
  ],
};

export const cookies: Doc = {
  title: "Cookies & storage notice",
  version: "2026-10-27b",
  intro: "SEKT uses essential storage to work. Advertising cookies are only used if you say yes.",
  sections: [
    { h: "Essential (always on)", p: [
      "Sign-in session (Firebase Authentication, stored in your browser's local storage/IndexedDB). It keeps you signed in.",
      "Your cookie choice, and small interface preferences such as a dismissed banner.",
      "Bot protection on sign-up and sign-in (Google reCAPTCHA), which protects accounts from automated abuse.",
    ] },
    { h: "Advertising measurement (only with your consent)", p: [
      "If you choose \"Accept\" in the cookie notice, we load Google's tag (Google Ads). It sets cookies such as _gcl_au and reads Google's ad-click identifier, so we can see which of our ads led to a new account. These cookies last up to 90 days.",
      "If you choose \"Essential only\", Google's tag is never loaded. You can change your choice at any time under Settings → Cookies.",
    ] },
    { h: "Third parties", p: [
      "If you use \"Continue with Google\", Google's sign-in window may set its own cookies under Google's privacy policy.",
    ] },
  ],
};

export const deletion: Doc = {
  title: "Delete your SEKT account or data",
  version: "2026-11-03",
  intro: `How to delete your ${BRAND.name} account, or just some of your data, in the SEKT app (SEKT: AI Video Editor on Google Play) or on sektvideo.com. Deletion is free and you don't need to contact us.`,
  sections: [
    { h: "Delete your whole account", p: [
      "1. Open the SEKT app, or sign in at sektvideo.com.",
      "2. Go to Settings → Your data.",
      "3. Tap Delete my account, type DELETE to confirm, then tap Delete everything.",
      "Your account is deleted straight away. If you subscribed through Google Play, also cancel the subscription in the Play Store (Payments & subscriptions), because Google handles those charges.",
      `Can't sign in? Email ${BRAND.privacy} from the address on your account and ask us to delete it. We'll confirm it's you and delete it within 30 days.`,
    ] },
    { h: "Delete some data and keep your account", p: [
      "A project, with its clips, versions and exports: on the home screen, tap the bin icon on the project, then confirm.",
      "A single clip or music track: open the project, then tap the bin icon next to it in the media list.",
      "A shared watch link: open the video's Share for review window and tap Turn off link. The link stops working immediately.",
      "Original uploads are also deleted automatically after 7 days on the free plan, or 30 days on paid plans.",
    ] },
    { h: "What is deleted", p: [
      "Deleting your account removes your profile (name and email), sign-in, projects, uploaded clips, analysis, versions, exports, credits and credit history, usage records, notification tokens and support messages. Share links stop working.",
    ] },
    { h: "What we keep, and for how long", p: [
      "Payment records: 5 years, as tax law requires.",
      "Consent, copyright takedown, abuse report and strike records, and a minimal record that the account was deleted: up to 3 years, to handle disputes and meet legal duties.",
      "Server logs: up to 30 days.",
      "Details are in the Privacy Policy (sektvideo.com/legal/privacy).",
    ] },
  ],
};

export const refunds: Doc = {
  title: "Refund Policy",
  version: "2026-11-21",
  intro: "If SEKT isn't right for you, you can get your money back. Payments are handled by Dodo Payments, the merchant of record for all our orders, so refunds are paid back through Dodo Payments.",
  sections: [
    { h: "14-day money-back guarantee", p: [
      "You can ask for a full refund within 14 days of any payment: a new subscription (monthly or yearly), a renewal, or a credit pack, as long as you've used no more than 10% of the AI credits that payment gave you. That's up to 15 credits on Creator, 30 on Pro, or a tenth of a credit pack. You don't need to give a reason.",
      "AI edits cost us real money to run, so once you've used more than 10% of a payment's credits, or after 14 days, that payment isn't refundable, except where the law where you live requires it. You can still cancel any time to stop future payments.",
    ] },
    { h: "How to ask for a refund", p: [
      `Email us at ${BRAND.support} from the address on your SEKT account, or reply to the receipt email Dodo Payments sent you, and ask for a refund.`,
      "We check the 14 days and the credits used, then refund it through Dodo Payments. You'll get an email when it's done.",
      "Refunds go back to the card or payment method you paid with. Most banks show them within 5 to 10 working days.",
    ] },
    { h: "What happens after a refund", p: [
      "A refunded subscription is cancelled and your account moves to the free plan. Your projects stay. Credits from a refunded plan or credit pack are removed.",
      "If you only want to stop future payments, you don't need a refund: cancel any time in Settings and your plan stays active until the end of the period you've paid for.",
    ] },
    { h: "Fair use", p: [
      "We check credit use on every refund request. We may also decline repeated refund requests from the same person, or refunds used to get AI editing for free, except where the law gives you a right to a refund.",
    ] },
  ],
};

export const DOCS = { terms, privacy, aup, cookies, deletion, refunds };
