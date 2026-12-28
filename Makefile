.PHONY: test

test:
	swift test
	python3 -m unittest discover -s analysis -p 'test_*.py'
