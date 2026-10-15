class Problem(Exception):
 def __init__(self, code, message, status=400, details=None): self.code, self.message, self.status, self.details = code, message, status, details or {}

def check(condition, message, code='invalid_input', status=400):
 if not condition: raise Problem(code, message, status)
