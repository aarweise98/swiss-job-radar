from .adzuna import AdzunaSource
from .arbeitsagentur import ArbeitsagenturSource
from .jobsch import JobsChSource
from .linkedin import LinkedInSource
from .workday import WorkdaySource

SOURCES = {
    "jobsch": JobsChSource,
    "linkedin": LinkedInSource,
    "workday": WorkdaySource,
    "arbeitsagentur": ArbeitsagenturSource,
    "adzuna": AdzunaSource,
}

SOURCE_LABELS = {
    "jobsch": "jobs.ch",
    "linkedin": "LinkedIn",
    "workday": "Arbeitgeber (Workday)",
    "arbeitsagentur": "Bundesagentur für Arbeit",
    "adzuna": "Adzuna",
}
