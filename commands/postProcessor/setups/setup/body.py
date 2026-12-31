class SetupBody:

    def WriteBody(self, rotationAngle: float, preserveRotation: bool) -> int:
        self._operations.SetLineNumber(self._lineNumber)
        self._operations.WriteBody(rotationAngle, preserveRotation)
        self._lineNumber = self._operations.lineNumber
