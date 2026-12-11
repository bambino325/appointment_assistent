import pytest

from app.agent.confirmation import is_agreement, is_decline, name_was_given
from app.core.text import cyrillic_to_latin, fold


def test_cyrillic_to_latin_handles_digraphs_and_case():
    assert cyrillic_to_latin("Желим шишање сутра") == "Želim šišanje sutra"
    assert cyrillic_to_latin("Љубица, Њујорк, Џон") == "Ljubica, Njujork, Džon"
    assert cyrillic_to_latin("Đorđe ćao 064 123") == "Đorđe ćao 064 123"  # latinica ostaje


def test_fold_drops_diacritics_and_case():
    assert fold("Šišanje ĐORĐE čćž") == "sisanje djordje ccz"
    assert fold("Ђорђе") == "djordje"


@pytest.mark.parametrize(
    "text",
    ["Ne, odustajem", "ne", "Ne želim", "Nemoj", "no thanks", "No, don't", "Don’t book it", "never mind",
     "Не, одустајем", "Da, ali ne treba mi podsetnik", "Promenio sam mišljenje", "stop"],
)  # fmt: skip
def test_decline_is_detected(text):
    assert is_decline(text)


@pytest.mark.parametrize(
    "text",
    ["Da", "Da, potvrđujem", "Može", "Važi, hvala", "yes please", "Sounds good", "Ipak da", "Da, otkaži",
     "Prvi termin", "Zovem se Petar Petrović, petar@test.local", "Nedelja mi odgovara", "Da, pomeri"],
)  # fmt: skip
def test_agreement_is_not_a_decline(text):
    assert not is_decline(text)


@pytest.mark.parametrize(
    "text",
    ["Da", "da, potvrđujem", "Može", "Važi, hvala", "yes please", "Sounds good", "Ipak da", "Da, otkaži",
     "Da, pomeri", "OK", "Да, потврђујем", "Yes, please confirm"],
)  # fmt: skip
def test_agreement_is_detected(text):
    assert is_agreement(text)


@pytest.mark.parametrize(
    "text",
    ["Ana Anić, ana@test.local", "Prvi termin", "Zovem se Petar, 064 123 4567", "Ne, odustajem",
     "Da, ali ne treba mi podsetnik", "Šta košta šišanje?", "Utorak ujutru"],
)  # fmt: skip
def test_new_details_or_refusal_is_not_agreement(text):
    assert not is_agreement(text)


def test_email_address_is_not_read_as_yes_or_no():
    assert is_agreement("Da, potvrđujem. Ime: Pera, email: ne.maric@test.local")
    assert not is_agreement("da.jovic@test.local")


def test_name_must_come_from_the_customer():
    said = ["Biram termin: Marko, petak u 12:15", "Zovem se Petar Petrović", "kod Marka"]
    assert name_was_given("Petar Petrovic", said)
    assert name_was_given("Петар", said)
    assert not name_was_given("Marko", said)  # ime frizera iz dugmeta za izbor termina
    assert not name_was_given("Jovan", ["jovan@test.local"])  # pogođeno iz adrese
    picks = ["Biram uslugu: Šišanje, frizer: Marko, kada: sutra.", "Biram frizera: Marko"]
    assert not name_was_given("Marko", picks)
    english = [
        "I choose service: Haircut, barber: Marko, when: today. Which times are free?",
        "I choose barber: Marko",
        "I choose slot: Marko, Friday 11 December at 12:15",
    ]
    assert not name_was_given("Marko", english)
    assert is_agreement("Yes, I confirm. Name: Peter Smith, email: peter@test.local")
    assert is_decline("No, never mind")
