from django.core.management.base import BaseCommand

from games.ops.telegram.channels.advent import preview_advent_to_admin


class Command(BaseCommand):
    help = 'Render an advent day channel post and send it to the admin chat only.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--number', type=int,
            help='Preview a specific day, including one not out yet.',
        )

    def handle(self, *args, **options):
        ok, message = preview_advent_to_admin(number=options.get('number'))
        if ok:
            self.stdout.write(self.style.SUCCESS(message))
        else:
            self.stderr.write(message)
