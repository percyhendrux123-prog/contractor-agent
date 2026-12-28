# Security

Please do not open a public issue for a security problem. Use GitHub's private reporting: the
**Security** tab, then **Report a vulnerability**. Say how to reproduce it. There is no bounty.

Worth reporting: a text accepted without Twilio's signature, a photo fetched from anywhere but
Twilio, a file written outside the job's own folder, a report treated as approved without a person,
or a note that makes the reader do something other than fill in a draft.

Keep keys in the environment, never in `job.json`, and keep the `jobs/` folder private: it holds
names, phone numbers and site photos.
