from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User


class SignUpForm(UserCreationForm):
    username = forms.CharField(
        label="Nama pengguna", max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none"}),
        help_text="Huruf, angka, dan @/./+/-/_ saja.")
    password1 = forms.CharField(
        label="Kata sandi", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Minimal 8 karakter dan tidak boleh terlalu umum.")
    password2 = forms.CharField(
        label="Ulangi kata sandi", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username",)


class SignInForm(AuthenticationForm):
    username = forms.CharField(
        label="Nama pengguna",
        widget=forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none"}))
    password = forms.CharField(
        label="Kata sandi", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class CSVField(forms.FileField):
    def __init__(self, **kwargs):
        super().__init__(widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}), **kwargs)

    def clean(self, data, initial=None):
        file = super().clean(data, initial)
        if not file.name.lower().endswith(".csv"):
            raise forms.ValidationError("Pilih berkas dengan ekstensi .csv.")
        return file


class CSVImport(forms.Form):
    name = forms.CharField(label="Nama dataset", max_length=200)
    file = CSVField(label="Berkas CSV", help_text="Gunakan CSV UTF-8 dengan baris judul kolom.")
    text_column = forms.CharField(label="Nama kolom komentar", initial="text", max_length=200)
    label_column = forms.CharField(label="Nama kolom label (opsional)", required=False, max_length=200,
                                   widget=forms.TextInput(attrs={"placeholder": "label"}),
                                   help_text="Kosongkan untuk data tanpa label. Label: positif, negatif, atau netral.")


class YouTubeImport(forms.Form):
    name = forms.CharField(label="Nama dataset", max_length=200)
    video = forms.CharField(label="URL atau ID video publik", max_length=500)
    limit = forms.IntegerField(label="Batas komentar", min_value=1, initial=100)


class AnnotationImport(forms.Form):
    file = CSVField(label="CSV hasil anotasi")
