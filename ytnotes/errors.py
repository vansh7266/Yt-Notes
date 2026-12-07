class YtNotesError(Exception):
    """An error with a message that is safe to show to the user."""


class TranscriptError(YtNotesError):
    """The transcript could not be fetched."""


class NotesError(YtNotesError):
    """The notes server could not produce notes."""