"""One module per subcommand. `workq.cli` finds them by listing this package.

A command module defines `register(subparsers)`. It adds its own parser and calls
`parser.set_defaults(run=function)`, where `function(args)` returns an exit status.
"""
