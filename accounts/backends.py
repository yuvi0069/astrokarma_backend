from django.contrib.auth.backends import ModelBackend

from .models import User


class EmailOrUsernameBackend(ModelBackend):
    """Log in with either the username or the email (case-insensitive).

    Used by every Django login: the JWT token endpoint and the admin login page.
    The username is tried first, because Django usernames may contain "@".
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        identifier = username if username is not None else kwargs.get(User.USERNAME_FIELD)
        if not identifier or password is None:
            return None
        identifier = identifier.strip()

        user = User.objects.filter(username=identifier).first()
        if user is None and "@" in identifier:
            # Emails are unique ignoring case (see the unique_user_email_ci constraint).
            user = User.objects.filter(email__iexact=identifier).first()

        if user is None:
            # Hash anyway so a missing account takes as long as a wrong password.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
