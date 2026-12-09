# Log failed API key attempts

Saw a big spike of 401s in the nginx log last night - looks like someone is
throwing random keys at the API. Our own app log only has the generic access
line (`GET /customers 401 anonymous`), which tells me nothing.

Please log a warning whenever a request comes in with an API key that doesn't
work (unknown, wrong, revoked). I want to be able to tell the attempts apart
(which key was tried) and see where they're coming from (client IP), so I can
block them / rotate keys if one of ours is involved.
