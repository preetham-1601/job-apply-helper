from jobhelper.filler import pick_next


def b(t):
    return {"id": t, "text": t, "frame": 0}


def test_never_presses_submit_or_sign_in():
    assert pick_next([b("Submit Application")], allow_entry=True) is None
    assert pick_next([b("Review and Submit")], allow_entry=True) is None
    assert pick_next([b("Sign In"), b("Create Account")], allow_entry=True) is None
    assert pick_next([b("Apply with LinkedIn")], allow_entry=True) is None
    assert pick_next([b("I Agree")], allow_entry=True) is None


def test_moves_forward():
    assert pick_next([b("Back"), b("Save and Continue")], allow_entry=False)["text"] == "Save and Continue"
    assert pick_next([b("Next")], allow_entry=False)["text"] == "Next"
    # 'Apply' only starts an application, and only on a page where nothing was filled
    assert pick_next([b("Apply")], allow_entry=False) is None
    assert pick_next([b("Autofill with Resume"), b("Apply Manually")], allow_entry=True)["text"] == "Apply Manually"
