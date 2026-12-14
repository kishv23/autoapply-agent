import time

from autoapply.apply.quickfill import fit_value


def test_salary_box_gets_a_plain_number():
    assert fit_value({"label": "What is your Current Fixed component?*", "numeric": True}, "INR 4.6 LPA") == "460000"
    assert fit_value({"label": "Expected CTC (in LPA)", "error": "Invalid input"}, "8.5 LPA") == "8.5"
    assert fit_value({"label": "Years of experience", "numeric": True}, "1 year") == "1"
    assert fit_value({"label": "Notice (days)", "error": "Enter a whole number"}, "0.5") == "1"


def test_text_boxes_are_left_alone_but_never_too_long():
    assert fit_value({"label": "Why us?"}, "Because INR 4.6 LPA") == "Because INR 4.6 LPA"
    assert fit_value({"label": "City", "maxlength": 4}, "Pune, India") == "Pune"


def test_role_families_and_level():
    from autoapply.filters import title_ok
    for t in ["AI Engineer Intern", "Machine Learning Intern", "GTM Engineer", "Data Analyst Intern", "Business Analyst - Fresher",
              "Product Management Intern", "Associate Product Manager", "SDE Intern", "Full Stack Developer Intern"]:
        assert title_ok(t), t
    for t in ["Senior Software Engineer", "Production Intern", "Telecaller", "HR Intern", "Product Manager"]:
        assert not title_ok(t), t


def test_pay_floor_any_currency():
    from autoapply.filters import pay_ok, monthly_pay_inr
    assert not pay_ok({"description": "Stipend: ₹15,000 /month"})[0]
    assert not pay_ok({"description": "Salary: 25k per month"})[0]
    assert not pay_ok({"description": "Unpaid internship"})[0]
    assert pay_ok({"description": "Stipend ₹ 20,000 - 40,000 per month"})[0]          # the top of the range counts
    assert pay_ok({"description": "CTC 4-6 LPA"})[0] and pay_ok({"description": "$1,000/month"})[0]
    assert pay_ok({"description": "We have 3 years experience"})[0]                    # no pay stated: fine
    assert monthly_pay_inr("€1.500 per month") == 138000
