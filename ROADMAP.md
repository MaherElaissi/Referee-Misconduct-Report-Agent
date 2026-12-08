# Roadmap

46 tasks in 8 phases. Generated from `docs/tasks.yaml`; edit that file, then run `python scripts/build_roadmap.py`.
Each phase is a GitHub milestone and each task a GitHub issue (`python scripts/sync_issues.py`).

## Phase 0 - Answers and inputs

Goal: Collect everything the build depends on before writing code.

- [ ] **T01** Confirm report form, recipient emails and CCs per league (EMSA, EDSA, ACAC) _(discovery, leagues)_
- [ ] **T02** Confirm deadlines per league _(discovery, leagues)_
- [ ] **T03** Confirm signature, one-report-per-person and caution-only rules _(discovery, leagues)_
- [ ] **T04** Ask leagues whether a US-based AI service may read gamesheets _(discovery, privacy)_
- [ ] **T05** Collect 10-20 past gamesheets as a test set _(discovery, ai)_
- [ ] **T06** Download the ASA fillable misconduct PDF and list its field names _(discovery, pdf)_
- [ ] **T07** Find the registration ID format for each league _(discovery, validation)_
- [ ] **T08** Check whether rosters can be exported from Ref Centre or ArbiterSports _(discovery, validation)_

## Phase 1 - Accounts and project setup

Goal: All accounts, keys and the empty project ready.

- [ ] **T09** Create the Telegram bot with @BotFather _(setup, telegram)_
- [ ] **T10** Create Gemini API key on a paid tier _(setup, ai)_
- [ ] **T11** Create Anthropic API key _(setup, ai)_
- [ ] **T12** Set up Google Cloud project and Gmail API (gmail.send scope) _(setup, email)_
- [ ] **T13** Scaffold the Python project _(setup)_
- [ ] **T14** Add CI (lint + tests) with GitHub Actions _(setup, ci)_

## Phase 2 - Receive and extract (MVP weekend 1)

Goal: Send a gamesheet to the bot and get correct JSON back.

- [ ] **T15** Bot skeleton: long polling, allow-list, /start and /help _(telegram, mvp)_
- [ ] **T16** Receive the gamesheet file and download it _(telegram, mvp)_
- [ ] **T17** Image preprocessing _(ai, mvp)_
- [ ] **T18** Define the extraction schema _(ai, mvp)_
- [ ] **T19** Gemini extraction with structured output _(ai, mvp)_
- [ ] **T20** Model bake-off script on the test set _(ai, quality)_

## Phase 3 - PDF (MVP weekend 2)

Goal: A filled, flattened ASA PDF that looks right in Chrome and Acrobat.

- [ ] **T21** Map report fields to ASA PDF field names _(pdf, mvp)_
- [ ] **T22** Fill and flatten the PDF with pypdf _(pdf, mvp)_
- [ ] **T23** Handle long narratives _(pdf)_
- [ ] **T24** Render a PNG preview of the filled PDF _(pdf, mvp)_
- [ ] **T25** PDF tests _(pdf, quality)_

## Phase 4 - Conversation and validation (MVP weekend 3)

Goal: A full red card answered in under 3 minutes on a phone.

- [ ] **T26** Conversation state machine with persistence _(telegram, mvp)_
- [ ] **T27** Question script sections A-E with buttons _(telegram, mvp)_
- [ ] **T28** IFAB Law 12 enums for send-off and caution reasons _(mvp, validation)_
- [ ] **T29** Validation rules _(validation, mvp)_
- [ ] **T30** Second-model check on IDs and jersey numbers _(ai, validation)_
- [ ] **T31** Review screen: summary + preview + Send / Edit / Cancel _(telegram, mvp)_
- [ ] **T32** Multiple send-offs and official/spectator flows _(telegram)_

## Phase 5 - Email and audit (MVP weekend 4)

Goal: First real report sent and logged.

- [ ] **T33** Send the PDF with the Gmail API (CC yourself) _(email, mvp)_
- [ ] **T34** League routing from leagues.yaml _(email, leagues, mvp)_
- [ ] **T35** Audit store _(audit, mvp)_
- [ ] **T36** /history command and resend _(telegram, audit)_
- [ ] **T37** Retention job _(privacy, audit)_

## Phase 6 - Deploy

Goal: Bot runs 24/7 in a Canadian region for about $0/month.

- [ ] **T38** Dockerfile and webhook mode _(deploy)_
- [ ] **T39** Deploy to Cloud Run (Toronto/Montreal) or Azure Functions (Canada Central) _(deploy)_
- [ ] **T40** Secrets and storage in the cloud _(deploy, privacy)_
- [ ] **T41** Error alerts _(deploy)_
- [ ] **T42** End-to-end dry run, then first real report _(deploy, quality)_

## Phase 7 - Later

Goal: Nice-to-haves after the MVP proves itself.

- [ ] **T43** Deadline reminders for unsent drafts _(enhancement)_
- [ ] **T44** Roster import for automatic cross-checks _(enhancement, validation)_
- [ ] **T45** WhatsApp Cloud API channel _(enhancement)_
- [ ] **T46** Support other referees _(enhancement)_
