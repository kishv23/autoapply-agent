"""Short, site-specific hints given to the agent. Edit freely: plain English, no code.

`done` phrases are extra confirmation text for that site (on top of the generic ones).
"""

PLAYBOOKS = {
    "linkedin": {
        "hint": "Prefer the 'Easy Apply' button. It opens a dialog with several steps (contact info, resume, "
                "questions, review). Fill every field in the dialog, then click 'Next' / 'Review' / 'Continue'. "
                "The last button is 'Submit application' (mark it final_submit). Untick 'Follow <company>' before "
                "submitting. If only a plain 'Apply' button exists it opens the employer's own site in a new tab: "
                "click it and continue there. Never click 'Save', 'Message', or 'Share'.",
        "done": ["your application was sent", "application sent", "applied"],
    },
    "naukri": {
        "hint": "Click 'Apply' on the job page. If it says 'Applied' / 'Successfully applied' straight away, it's done. Naukri may "
                "open a chat-style side drawer (chatbot) that asks questions one at a time: answer the newest question at the bottom; "
                "suggestion lists / chips are 'option' elements: click the best fit (functional area: Product Management / "
                "Strategy / Business Operations / Analytics, closest to the job). If it asks to upload the resume and that fails "
                "or 'Skip' exists, skip it (Naukri has the resume on the profile). Then "
                "the chat panel asks questions one at a "
                "time: type the answer into the chat box (or pick a chip/radio option) and click 'Save'/'Send' (it may not be a "
                "real button; if missing, press Enter), then answer the next one. CTC questions are in Lacs per annum: use "
                "ANSWERS current_ctc_lpa / expected_ctc_lpa. 'Apply on company site' opens the employer's site in a new tab: continue there.",
        "done": ["successfully applied", "applied successfully", "you have successfully applied"],
    },
    "internshala": {
        "hint": "Click 'Apply now', then 'Proceed to application' if asked. Fill the cover letter ('Why should you "
                "be hired for this role?'), availability ('Yes, I am available to join immediately' only if "
                "ANSWERS say so, else choose the honest option) and any assessment questions, then 'Submit'.",
        "done": ["application submitted", "applied successfully", "your application has been submitted"],
    },
    "wellfound": {
        "hint": "Click 'Apply'. A panel opens with a note to the hiring team: write a short, specific note "
                "(max 100 words) from PROFILE, then click 'Send application' (final_submit).",
        "done": ["application sent", "applied"],
    },
    "unstop": {
        "hint": "Click 'Apply' / 'Register'. Fill the registration form fields and any questions, then submit. "
                "Do not create team entries or invite anyone.",
        "done": ["successfully applied", "registered successfully", "application submitted"],
    },
    "cutshort": {
        "hint": "Click 'Apply'. Answer any screening questions, then submit.",
        "done": ["applied", "application submitted"],
    },
    "indeed": {"hint": "INDEED. On the job page: 'Apply now' / 'Easily apply' = the application runs on Indeed "
                       "(smartapply.indeed.com, several steps); 'Apply on company site' opens the employer's own site (continue "
                       "there). Steps: (1) contact info: check name/email/phone/city from FACTS, Continue. (2) If it asks to verify "
                       "your phone with a code sent by SMS: stop with outcome 'login_required' (only the candidate gets that code). "
                       "(3) Resume: choose the uploaded resume file (or 'Resume options' > 'Upload a different file' and upload); "
                       "Continue. (4) Relevant experience: job title + company from PROFILE, Continue. (5) Employer questions: answer "
                       "every one (they're required), Continue. (6) Review page: click 'Submit your application' (final_submit). "
                       "After the confirmation screen, STOP: extra steps offered after submitting (AI recruiter questions, surveys) "
                       "are optional, never do them. Never click 'Save draft', 'Exit', 'Report job' or 'Save'.",
               "done": ["your application has been submitted", "application submitted", "you've applied", "applied to this job"]},
    "glassdoor": {"hint": "Click 'Easy Apply' (Indeed-powered steps: continue through each, then 'Submit your application') or "
                          "'Apply on employer site' (continue there).", "done": ["your application has been submitted", "application submitted"]},
    "instahyre": {"hint": "Click 'Apply' / 'Interested'. Answer any questions, then confirm.", "done": ["applied", "application sent"]},
    "iimjobs": {"hint": "Click 'Apply'. Answer the recruiter's questions if a form appears, then 'Submit' (final_submit).",
                "done": ["applied successfully", "you have applied", "application submitted"]},
    "hirist": {"hint": "Click 'Apply'. Answer screening questions, then 'Submit' (final_submit).", "done": ["applied successfully", "applied"]},
    "foundit": {"hint": "Click 'Apply'. Fill any questions, then submit. 'Apply on company site' opens the employer's site: continue there.",
                "done": ["applied successfully", "application submitted"]},
    "shine": {"hint": "Click 'Apply'. Answer questions if asked, then submit.", "done": ["applied successfully", "you have applied"]},
    "apna": {"hint": "Click 'Apply for job'. Answer questions, then submit. If it asks you to call or WhatsApp the employer, stop with "
                     "outcome 'needs_human'.", "done": ["applied", "application sent"]},
    "workatastartup": {"hint": "YC Work at a Startup: click 'Apply'. A box asks for a short note to the founders: write 60-100 words from "
                               "PROFILE on why this company, then 'Send' (final_submit).", "done": ["application sent", "applied"]},
    "wttj": {"hint": "Welcome to the Jungle / Otta: click 'Apply'. Some jobs apply in-app (answer and submit), others open the employer's "
                     "site (continue there).", "done": ["application sent", "you applied", "applied"]},
    **{k: {"hint": "Job listing on a remote-job board. Click the button that applies ('Apply for this position' / 'Apply now' "
                   "/ 'Apply'): it opens the employer's own application page; continue and complete the form there. "
                   "Never sign up for the board itself.", "done": []}
       for k in ("weworkremotely", "remotive", "remoteok", "jobicy", "himalayas", "arbeitnow")},
    "greenhouse": {"hint": "Single-page form. Upload resume, fill all fields, click 'Submit application'.", "done": []},
    "lever": {"hint": "Single-page form. Upload resume first (it pre-fills fields), check them, fill the rest, "
                      "click 'Submit application'.", "done": []},
    "ashby": {"hint": "Single-page form. Upload resume, fill all fields, click 'Submit Application'.", "done": []},
    "other": {"hint": "Employer career site. If it requires creating an account or signing in, stop with outcome "
                      "'login_required'. Otherwise find the application form and complete it.", "done": []},
}


# Forms the agent lands on after clicking "Apply" (picked by the page's address, step by step).
FORM_PLAYBOOKS = [
    (r"docs\.google\.com/forms|forms\.gle", "googleforms", {
        "hint": "GOOGLE FORM, possibly several pages. Each question is a block with a title. Multiple choice = "
                "radio elements (use 'check' on the option's id), checkboxes = 'check' each that applies, dropdowns "
                "= 'select' with the option text, short/long answers = 'fill', dates = 'fill' as YYYY-MM-DD. Answer "
                "EVERY question on the page (required ones are marked *), then click 'Next'; on the last page click "
                "'Submit' (final_submit). Never click 'Clear form' or 'Back'. If asked to upload a file (it opens a "
                "Google Drive picker): if ANSWERS has resume_link, put that link in any 'resume link' field; otherwise "
                "list the upload question in unknown_questions. 'Record my email' / 'Send me a copy': tick if required.",
        "done": ["your response has been recorded", "response has been recorded", "thanks for submitting"]}),
    (r"typeform\.com", "typeform", {
        "hint": "TYPEFORM: one question per screen. Answer it, then click 'OK' / 'Next' or press Enter. The last screen "
                "has 'Submit' (final_submit).", "done": ["thanks for completing", "thank you", "all done"]}),
    (r"tally\.so", "tally", {"hint": "TALLY form, may have pages: answer all, 'Next', then 'Submit' (final_submit).",
                              "done": ["thanks for completing", "thank you"]}),
    (r"forms\.office\.com|forms\.microsoft\.com", "msforms", {
        "hint": "MICROSOFT FORM: answer every question (radio = check), then 'Next' / 'Submit' (final_submit).",
        "done": ["your response was submitted", "thanks!"]}),
    (r"jotform\.com|airtable\.com/app|zfrmz\.|forms\.zohopublic", "webform", {
        "hint": "Web form (Jotform/Airtable/Zoho): answer every field, page by page, then submit (final_submit).",
        "done": ["thank you", "submission received", "successfully submitted"]}),
    (r"myworkdayjobs\.com|myworkday\.com|wd\d+\.myworkdaysite\.com", "workday", {
        "hint": "WORKDAY. Flow: 'Apply' -> choose the FIRST option ('Autofill with Resume') -> sign-in page: Edge has filled "
                "the saved email and password, the agent presses 'Sign In' itself (you NEVER type a password and NEVER "
                "create an account: if the boxes are empty, stop with outcome 'login_required') -> upload the resume -> "
                "each step 'My Information', 'My Experience', 'Application Questions', 'Voluntary Disclosures', 'Self "
                "Identify': fill the empty required fields top to bottom, then 'Save and Continue' -> 'Review' -> 'Submit' "
                "(final_submit). Workday dropdowns are buttons that open a list: use select with the plain answer. "
                "'How did you hear about us' = 'Job Board' or 'LinkedIn'. Phone: 'Country Phone Code' = India (+91), "
                "'Phone Device Type' = Mobile, number without +91.",
        "done": ["thank you for applying", "application has been submitted", "successfully submitted", "submitted successfully"]}),
    (r"taleo\.net|successfactors|icims\.com|oraclecloud\.com/hcm", "account_ats", {
        "hint": "This careers system needs an account. If you see a sign-in / create-account page, stop with outcome "
                "'login_required'. If already signed in, fill the steps and submit.", "done": ["thank you for applying",
                "application has been submitted", "successfully submitted"]}),
]


def for_url(url: str, ats: str) -> tuple[str, dict]:
    """The playbook for the page the agent is on now (a LinkedIn job can lead to a Google Form)."""
    import re
    for pat, key, pb in FORM_PLAYBOOKS:
        if re.search(pat, url or "", re.I):
            return key, pb
    from ..sources import site_of
    here = site_of(url or "")
    if here and here in PLAYBOOKS and here != ats:      # e.g. a job found elsewhere that applies through Indeed
        return here, PLAYBOOKS[here]
    return ats, for_site(ats)


def for_site(ats: str) -> dict:
    return PLAYBOOKS.get(ats, PLAYBOOKS["other"])
