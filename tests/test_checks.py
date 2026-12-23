"""Checks that stop wrong or missing answers from slipping through the form fillers.

Each test is a bug seen on a real application form. Run: .venv\\Scripts\\python -m unittest discover tests
"""
import unittest

from jobhunter import checks

WORKDAY_DEGREES = ["Select One", "Associates Degree", "Bachelor of Arts (BA)", "Bachelor of Fine Arts (BFA)",
                   "Bachelor of Science (BS)", "Bachelors Degree", "Masters of Arts (MA)",
                   "Master of Business Administration (MBA)", "Masters of Science (MS)", "Masters Degree",
                   "Doctorate (PhD)", "High School Diploma or GED"]


class Degrees(unittest.TestCase):
    def test_science_degree_never_becomes_arts(self):
        # The list had "Masters of Arts (MA)" before "Masters of Science (MS)"; the first "master" option was picked.
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "M.Sc. Analytical Chemistry"), "Masters of Science (MS)")
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "B.Sc. Chemical Engineering"), "Bachelor of Science (BS)")
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "B.S. in Economics"), "Bachelor of Science (BS)")

    def test_arts_degree_stays_arts(self):
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "B.A. History"), "Bachelor of Arts (BA)")
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "Master of Arts in English"), "Masters of Arts (MA)")

    def test_general_and_short_names(self):
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "Bachelor's degree"), "Bachelors Degree")
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "MBA"), "Master of Business Administration (MBA)")
        self.assertEqual(checks.best_degree(WORKDAY_DEGREES, "PhD Chemistry"), "Doctorate (PhD)")

    def test_no_wrong_field_fallback(self):
        # Only Arts and field-specific degrees on offer: a Science degree gets nothing, and the question goes to you.
        self.assertIsNone(checks.best_degree(["Bachelor of Arts (BA)", "Bachelor of Fine Arts (BFA)"], "B.Sc. Chemistry"))

    def test_existing_degree_on_form_checked(self):
        self.assertLess(checks.degree_score("Masters of Arts (MA)", "M.Sc. Chemistry"), 3)
        self.assertGreaterEqual(checks.degree_score("Masters of Science (MS)", "M.Sc. Chemistry"), 3)


class SearchLists(unittest.TestCase):
    def test_fallback_wordings(self):
        self.assertEqual(checks.search_terms("LinkedIn | Online Job Posting | Job Board"),
                         ["LinkedIn", "Online Job Posting", "Job Board"])
        self.assertEqual(checks.search_terms("Job Board > Indeed"), ["Indeed"])

    def test_suggestion_must_match_not_first(self):
        # Ashby used to click the first suggestion, whatever it said.
        texts = ["Columbus, Georgia, United States", "Columbus, Ohio, United States"]
        self.assertEqual(checks.match_suggestion(texts, "Columbus, Ohio"), 1)
        self.assertEqual(checks.match_suggestion(texts, "Columbus, OH"), 1)
        self.assertIsNone(checks.match_suggestion(["Dayton, Ohio"], "Columbus, OH"))
        self.assertEqual(checks.match_suggestion(["Yes", "No"], "no"), 1)


class FormValues(unittest.TestCase):
    def test_unchecked_is_not_checked(self):
        # "checked" is inside "unchecked": a required consent box was left unticked and the page looped.
        self.assertFalse(checks.same_value("unchecked", "checked", "checkbox"))
        self.assertTrue(checks.stuck("checkbox", "formField-acceptTerms", "unchecked", "checked"))
        self.assertFalse(checks.stuck("checkbox", "formField-acceptTerms", "checked", "Yes, I agree"))

    def test_values_compare_exactly(self):
        self.assertFalse(checks.same_value("Not a veteran", "No"))
        self.assertTrue(checks.same_value("North Carolina", "north carolina"))
        self.assertTrue(checks.same_value("LinkedIn", "LinkedIn | Job Board", "multiselect"))
        self.assertFalse(checks.same_value("Indeed", "LinkedIn | Job Board", "multiselect"))

    def test_read_back(self):
        self.assertTrue(checks.stuck("select", "formField-state", "Select One", "Ohio"))
        self.assertTrue(checks.stuck("multiselect", "formField-source", "", "LinkedIn"))
        self.assertFalse(checks.stuck("text", "formField-phoneNumber", "(614) 555-0100", "+1 614 555 0100"))
        self.assertTrue(checks.stuck("text", "formField-city", "", "Columbus"))
        self.assertFalse(checks.stuck("text", "formField-salary", "80,000", "80000"))


REVIEW = """My Information
First Name Jordan Last Name Example Email jordan@example.com Phone Number (614) 555-0100
My Experience
Job Title Lab Analyst Company Acme Labs
Job Title Research Assistant Company State University
Education School or University Example State University Degree Bachelor of Science (BS)
Resume Jordan_Example_Resume.pdf"""
CONTACT = {"first name": "Jordan", "last name": "Example", "email": "jordan@example.com", "phone": "614-555-0100"}


class ReviewPage(unittest.TestCase):
    def problems(self, text, titles=("Lab Analyst", "Research Assistant"), degrees=("B.S. in Chemistry",)):
        return checks.review_problems(text, CONTACT, list(titles), ["Example State University"], list(degrees),
                                      "Jordan_Example_Resume.pdf")

    def test_clean_page_passes(self):
        self.assertEqual(self.problems(REVIEW), [])

    def test_wrong_degree_found(self):
        out = self.problems(REVIEW.replace("Bachelor of Science (BS)", "Bachelor of Arts (BA)"))
        self.assertTrue(any("Arts degree" in p for p in out))

    def test_missing_job_resume_and_phone_found(self):
        out = self.problems(REVIEW.replace("Research Assistant", "").replace("Jordan_Example_Resume.pdf", "")
                            .replace("(614) 555-0100", ""))
        self.assertTrue(any("Research Assistant" in p for p in out))
        self.assertTrue(any("resume" in p for p in out))
        self.assertTrue(any("phone" in p for p in out))


class Confirmation(unittest.TestCase):
    def test_upload_message_is_not_a_confirmation(self):
        self.assertFalse(checks.confirmed("Jordan_Resume.pdf successfully uploaded", False, []))
        self.assertFalse(checks.confirmed("Thank you for applying", True, []))  # still on the Review page
        self.assertFalse(checks.confirmed("Thank you for applying", False, ["Field required"]))
        self.assertTrue(checks.confirmed("Thank you for applying!", False, []))
        self.assertTrue(checks.confirmed("Your application has been submitted.", False, []))


if __name__ == "__main__":
    unittest.main()
