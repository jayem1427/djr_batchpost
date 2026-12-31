from ...settings.settings import Settings
from ...line import Line

class SetupHeader(Line):
    @property
    def hasHeader(self):
        return self._operations is not None and self._operations.hasHeader

    def WriteHeaderStart(self) -> None:
        self._operations.WriteFirstHeaderStart()
        self._lineNumber = self._operations.lineNumber
    
    def WriteToolComments(self) -> None:
        self._operations.SetLineNumber(self._lineNumber)
        self._operations.WriteToolComments()
        self._lineNumber = self._operations.lineNumber
    
    def WriteHeaderEnd(self) -> None:
        self._operations.SetLineNumber(self._lineNumber)
        self._operations.WriteFirstHeaderEnd()
        self._lineNumber = self._operations.lineNumber

    def WriteHeader(self) -> None:
        # SETUP writes one setup per file
        if Settings(Settings.OPERATIONS_GROUPING) == Settings.OperationsGroupings.SETUP:
            self.WriteHeaderStart()
            self.WriteToolComments()
            self.WriteHeaderEnd()
        else: # SETUP_AND_TOOL and PER_OPERATION breaks the setup down further
            self._operations.SetLineNumber(self._lineNumber)
            self._operations.WriteHeader()
